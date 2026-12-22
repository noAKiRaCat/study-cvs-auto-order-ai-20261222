package local.cvs.batch;

import java.net.InetSocketAddress;
import java.net.URI;
import java.time.Duration;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.LocalDate;
import java.util.concurrent.atomic.AtomicInteger;

import com.sun.net.httpserver.HttpServer;
import io.zonky.test.db.postgres.embedded.EmbeddedPostgres;
import org.junit.jupiter.api.AfterAll;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.boot.SpringApplication;
import org.springframework.context.ConfigurableApplicationContext;
import org.springframework.jdbc.core.JdbcTemplate;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

class OrderJobTest {
    static final LocalDate TARGET = LocalDate.of(2027, 1, 1);
    static final String ITEM = """
            {"store_id":1,"product_id":1,"avg_7":10.0,"closing_stock":3,"shelf_life_days":2,
             "is_promo":false,"ai_predicted_sales":15.25,"llm_reason_jp":"週末の需要増"}
            """;
    static final String SECOND = ITEM.replace("\"product_id\":1", "\"product_id\":2");
    static final String BATCH = """
            {"as_of_date":"2026-12-31","target_date":"2027-01-01","trained_through":"2026-12-30",
             "items":[%s,%s]}
            """.formatted(ITEM, SECOND);
    static final AtomicInteger calls = new AtomicInteger();
    static volatile int failures;
    static volatile int errorCode;
    static volatile String response;
    static volatile String request;
    static HttpServer http;
    static EmbeddedPostgres pg;
    static ConfigurableApplicationContext context;
    static JdbcTemplate jdbc;
    static DailyRunner runner;

    @BeforeAll
    static void start() throws Exception {
        http = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        http.createContext("/predict", exchange -> {
            try (exchange) {
                request = new String(exchange.getRequestBody().readAllBytes(), StandardCharsets.UTF_8);
                int status = calls.incrementAndGet() <= failures ? errorCode : 200;
                byte[] bytes = (status == 200 ? response : "test failure").getBytes(StandardCharsets.UTF_8);
                exchange.sendResponseHeaders(status, bytes.length);
                try (var out = exchange.getResponseBody()) {
                    out.write(bytes);
                }
            }
        });
        http.start();
        pg = EmbeddedPostgres.builder().setPort(0).start();
        try (var db = pg.getPostgresDatabase().getConnection(); var stmt = db.createStatement()) {
            stmt.execute(Files.readString(Path.of("../db/schema.sql")));
            stmt.execute("""
                    INSERT INTO m_store VALUES (1,'shop','OFFICE','Tokyo');
                    INSERT INTO m_product SELECT i,'rice','ONIGIRI',2,50,120,0 FROM generate_series(1,2) i;
                    INSERT INTO t_daily_sales
                    SELECT d::date, 1, i, 10, 14, 1, false, 'SUNNY', 12, 6,
                           extract(isodow FROM d)>=6, false, false
                    FROM generate_series(1,2) i, generate_series('2026-12-25'::date, '2026-12-31','1 day'::interval) d;
                    """);
        }
        context = SpringApplication.run(BatchApplication.class,
                "--spring.datasource.url=" + pg.getJdbcUrl("postgres", "postgres"),
                "--spring.datasource.username=postgres", "--spring.datasource.password=",
                "--cvs.predict-url=http://127.0.0.1:" + http.getAddress().getPort() + "/predict",
                "--cvs.predict-timeout=1500ms",
                "--logging.level.root=WARN", "--logging.level.org.springframework.batch.core.step.AbstractStep=OFF");
        jdbc = context.getBean(JdbcTemplate.class);
        runner = context.getBean(DailyRunner.class);
    }

    @AfterAll
    static void stop() throws Exception {
        if (http != null) http.stop(0);
        if (context != null) context.close();
        if (pg != null) pg.close();
    }

    @BeforeEach
    void reset() {
        calls.set(0);
        failures = 0;
        errorCode = 503;
        response = BATCH;
        jdbc.execute("TRUNCATE t_order_recommendation, t_batch_job_log");
    }

    private void checkLog(String status, int changed) {
        var row = jdbc.queryForMap("SELECT * FROM t_batch_job_log ORDER BY job_execution_id DESC LIMIT 1");
        assertThat(row.get("job_name")).isEqualTo("orderRecommendationJob");
        assertThat(row.get("target_date").toString()).isEqualTo(TARGET.toString());
        assertThat(row.get("status")).isEqualTo(status);
        assertThat(row.get("records_processed")).isEqualTo((long) changed);
        assertThat(row.get("duration_ms")).isNotNull();
        if (status.equals("FAILED")) assertThat(row.get("error_message")).isNotNull();
        else assertThat(row.get("error_message")).isNull();
    }

    private void failRun() {
        assertThatThrownBy(() -> runner.runOrders(TARGET, "")).hasMessageContaining("Order recommendation failed");
        checkLog("FAILED", 0);
    }

    @Test
    void retriesThenIdempotentlyPublishesAndProtectsHumanDecisions() throws Exception {
        failures = 2;
        runner.runOrders(TARGET, "");
        assertThat(calls.get()).isEqualTo(3);
        assertThat(request).contains("\"as_of_date\":\"2026-12-31\"", "\"explain\":true", "\"language\":\"ja\"");
        checkLog("SUCCESS", 2);
        assertThat(jdbc.queryForObject("""
                SELECT count(*) FROM t_order_recommendation WHERE order_date='2027-01-01'
                  AND rule_based_qty=7 AND ai_recommended_qty=13 AND status='DRAFT'
                  AND ai_predicted_sales=15.25 AND llm_reason_jp='週末の需要増'
                """, Integer.class)).isEqualTo(2);
        runner.runOrders(TARGET, "");
        checkLog("SUCCESS", 0);
        jdbc.update("UPDATE t_order_recommendation SET status='APPROVED', human_final_qty=0 WHERE product_id=1");
        jdbc.update("UPDATE t_order_recommendation SET human_final_qty=9 WHERE product_id=2");
        response = BATCH.replace("15.25", "21").replace("週末の需要増", "販促").replace("false", "true");
        runner.runOrders(TARGET, "1,2");
        checkLog("SUCCESS", 1);
        assertThat(request).contains("\"promo_product_ids\":[1,2]");
        var rows = jdbc.queryForList("SELECT * FROM t_order_recommendation ORDER BY product_id");
        assertThat(rows).hasSize(2);
        assertThat(rows.get(0)).containsEntry("human_final_qty", 0).containsEntry("status", "APPROVED")
                .containsEntry("ai_recommended_qty", 13).containsEntry("llm_reason_jp", "週末の需要増");
        assertThat(rows.get(1)).containsEntry("human_final_qty", 9).containsEntry("status", "DRAFT")
                .containsEntry("ai_recommended_qty", 18).containsEntry("llm_reason_jp", "販促");
    }

    @Test
    void noRetryOnClientErrorAndBoundedRetryOnServerError() {
        failures = 99;
        errorCode = 409;
        failRun();
        assertThat(calls.get()).isEqualTo(1);
        errorCode = 503;
        failRun();
        assertThat(calls.get()).isEqualTo(4);
        assertThat(jdbc.queryForObject("SELECT count(*) FROM t_order_recommendation", Integer.class)).isZero();
    }

    @Test
    void timesOutWhenResponseBodyStalls() {
        var pending = new java.util.concurrent.ConcurrentLinkedQueue<com.sun.net.httpserver.HttpExchange>();
        http.createContext("/partial", exchange -> {
            pending.add(exchange);
            exchange.getRequestBody().readAllBytes();
            exchange.sendResponseHeaders(200, 100);
            exchange.getResponseBody().write('{');
            exchange.getResponseBody().flush();
        });
        try {
            var client = new ForecastClient(URI.create("http://127.0.0.1:" + http.getAddress().getPort() + "/partial"),
                    Duration.ofMillis(300));
            assertThatThrownBy(() -> client.fetch(TARGET.minusDays(1), "")).hasMessageContaining("attempt 3");
            assertThat(pending).hasSize(3);
        } finally {
            pending.forEach(com.sun.net.httpserver.HttpExchange::close);
            http.removeContext("/partial");
        }
    }

    @Test
    void rejectsStaleInvalidOrIncompleteForecastsWithoutChangingDrafts() throws Exception {
        runner.runOrders(TARGET, "");
        for (String bad : new String[]{"{", BATCH.replace("2027-01-01", "2027-01-02"),
                BATCH.replace("2026-12-30", "2027-01-01"), BATCH.replace(SECOND, ITEM),
                BATCH.replace("," + SECOND, ""), BATCH.replace("15.25", "-1"),
                BATCH.replace("10.0", "11.0"), BATCH.replace("stock\":3", "stock\":1")}) {
            response = bad;
            failRun();
        }
        assertThat(calls.get()).isEqualTo(9);
        assertThat(jdbc.queryForObject("SELECT count(*) FROM t_order_recommendation WHERE ai_recommended_qty=13",
                Integer.class)).isEqualTo(2);
    }

    @Test
    void missingSalesDayBlocksAllOrders() {
        jdbc.update("DELETE FROM t_daily_sales WHERE product_id=2 AND sales_date='2026-12-25'");
        try {
            failRun();
            assertThat(jdbc.queryForObject("SELECT count(*) FROM t_order_recommendation", Integer.class)).isZero();
        } finally {
            jdbc.update("""
                    INSERT INTO t_daily_sales VALUES
                    ('2026-12-25',1,2,10,14,1,false,'SUNNY',12,6,false,false,false)
                    """);
        }
    }

    @Test
    void lastRowConstraintFailureRollsBackWholeDay() {
        jdbc.execute("ALTER TABLE t_order_recommendation ADD CONSTRAINT test_failure CHECK(product_id<>2)");
        try {
            failRun();
            assertThat(jdbc.queryForObject("SELECT count(*) FROM t_order_recommendation", Integer.class)).isZero();
        } finally {
            jdbc.execute("ALTER TABLE t_order_recommendation DROP CONSTRAINT test_failure");
        }
    }
}
