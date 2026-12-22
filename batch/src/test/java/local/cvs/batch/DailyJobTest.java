package local.cvs.batch;

import java.nio.file.Files;
import java.nio.file.Path;
import java.sql.DriverManager;
import java.time.LocalDate;
import java.util.ArrayList;
import java.util.List;

import io.zonky.test.db.postgres.embedded.EmbeddedPostgres;
import org.junit.jupiter.api.AfterAll;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.springframework.boot.SpringApplication;
import org.springframework.context.ConfigurableApplicationContext;
import org.springframework.jdbc.core.JdbcTemplate;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

class DailyJobTest {
    @TempDir static Path root;
    static EmbeddedPostgres pg;
    static ConfigurableApplicationContext context;
    static DailyRunner runner;
    static JdbcTemplate jdbc;

    @BeforeAll
    static void start() throws Exception {
        pg = EmbeddedPostgres.builder().setPort(0).start();
        try (var db = pg.getPostgresDatabase().getConnection(); var stmt = db.createStatement()) {
            stmt.execute(Files.readString(Path.of("../db/schema.sql")));
            stmt.execute("""
                    INSERT INTO m_store SELECT i,'shop','OFFICE','Tokyo' FROM generate_series(1,10) i;
                    INSERT INTO m_product SELECT i,'rice','ONIGIRI',1,50,120,0 FROM generate_series(1,30) i;
                    """);
        }
        Files.createDirectories(root.resolve("daily"));
        context = SpringApplication.run(BatchApplication.class,
                "--spring.datasource.url=" + pg.getJdbcUrl("postgres", "postgres"),
                "--spring.datasource.username=postgres", "--spring.datasource.password=",
                "--cvs.data-dir=" + root, "--logging.level.root=WARN",
                "--logging.level.org.springframework.batch.core.step.AbstractStep=OFF");
        jdbc = context.getBean(JdbcTemplate.class);
        runner = context.getBean(DailyRunner.class);
    }

    @AfterAll
    static void stop() throws Exception {
        if (context != null) context.close();
        if (pg != null) pg.close();
    }

    private static Path input(LocalDate day) {
        return root.resolve("daily/" + day + ".csv");
    }

    private static Path output(LocalDate day) {
        return root.resolve("lake/sales/date=" + day + "/sales.parquet");
    }

    private static List<String> rows(LocalDate day, int sold) {
        var lines = new ArrayList<String>();
        lines.add(Sale.COLUMNS);
        for (int store = 1; store <= 10; store++) {
            for (int product = 1; product <= 30; product++) {
                lines.add(day + "," + store + "," + product + "," + sold
                        + ",20,1,false, rain ,12.5,-1.5," + (day.getDayOfWeek().getValue() >= 6) + ",false,true");
            }
        }
        return lines;
    }

    private static int count(LocalDate day) {
        return jdbc.queryForObject("SELECT count(*) FROM t_daily_sales WHERE sales_date=?", Integer.class, day);
    }

    private static void verifyArchive(LocalDate day, int sold) throws Exception {
        String file = output(day).toString().replace("'", "''");
        try (var db = DriverManager.getConnection("jdbc:duckdb:"); var stmt = db.createStatement();
             var rs = stmt.executeQuery("SELECT * FROM read_parquet('" + file
                     + "', hive_partitioning=false) ORDER BY store_id,product_id")) {
            int n = 0;
            while (rs.next()) {
                assertThat(rs.getDate("sales_date").toLocalDate()).isEqualTo(day);
                assertThat(rs.getInt("store_id")).isEqualTo(n / 30 + 1);
                assertThat(rs.getInt("product_id")).isEqualTo(n % 30 + 1);
                assertThat(rs.getInt("sales_qty")).isEqualTo(sold);
                assertThat(rs.getString("weather")).isEqualTo("RAIN");
                assertThat(rs.getDouble("temp_min")).isEqualTo(-1.5);
                assertThat(rs.getBoolean("is_promo")).isTrue();
                n++;
            }
            assertThat(n).isEqualTo(300);
        }
    }

    @Test
    void rerunReplacesOnePartitionAndRetainsExecutionHistory() throws Exception {
        LocalDate day = LocalDate.of(2025, 1, 1);
        for (int sold : List.of(4, 4, 6)) {
            Files.write(input(day), rows(day, sold));
            var job = runner.run(day);
            assertThat(count(day)).isEqualTo(300);
            assertThat(jdbc.queryForObject("SELECT sum(sales_qty) FROM t_daily_sales WHERE sales_date=?",
                    Integer.class, day)).isEqualTo(sold * 300);
            verifyArchive(day, sold);
            assertThat(jdbc.queryForObject("""
                    SELECT count(*) FROM t_batch_job_log WHERE job_execution_id=? AND status='SUCCESS'
                    AND records_processed=300 AND duration_ms >= 0 AND error_message IS NULL
                    """, Integer.class, job.getId())).isEqualTo(1);
        }
        assertThat(jdbc.queryForObject("SELECT count(*) FROM t_batch_job_log WHERE target_date=?",
                Integer.class, day)).isEqualTo(3);
        try (var files = Files.list(output(day).getParent())) {
            assertThat(files.toList()).containsExactly(output(day));
        }
    }

    @Test
    void invalidLateRowPreservesPreviousDayVersion() throws Exception {
        LocalDate day = LocalDate.of(2025, 1, 2);
        Files.write(input(day), rows(day, 4));
        runner.run(day);
        var dirty = rows(day, 9);
        dirty.set(280, dirty.get(280).replace(",9,20,", ",29,20,"));
        dirty.set(281, dirty.get(281).replace("false", "maybe"));
        Files.write(input(day), dirty);
        assertThatThrownBy(() -> runner.run(day)).hasMessageContaining("Import failed");
        assertThat(jdbc.queryForObject("SELECT sum(sales_qty) FROM t_daily_sales WHERE sales_date=?",
                Integer.class, day)).isEqualTo(1200);
        verifyArchive(day, 4);
        var failure = jdbc.queryForMap("""
                SELECT * FROM t_batch_job_log WHERE target_date=? AND status='FAILED' AND records_processed=0
                """, day);
        assertThat(failure.get("error_message").toString()).contains("rejected=2");
        assertThat(Files.readString(root.resolve("rejects/" + day + "-" + failure.get("job_execution_id") + ".txt")))
                .contains("Line 281", "invalid inventory", "Line 282", "invalid boolean");
        assertThat(jdbc.queryForObject("SELECT count(*) FROM t_sales_stage", Integer.class)).isZero();
    }

    @Test
    void missingTruncatedDuplicateOrWrongHeaderDoesNotPublish() throws Exception {
        LocalDate day = LocalDate.of(2025, 1, 3);
        assertThatThrownBy(() -> runner.run(day)).hasMessageContaining("Import failed");
        var lines = rows(day, 7);
        lines.removeLast();
        Files.write(input(day), lines);
        assertThatThrownBy(() -> runner.run(day)).hasMessageContaining("Import failed");
        lines.add(lines.get(1));
        Files.write(input(day), lines);
        assertThatThrownBy(() -> runner.run(day)).hasMessageContaining("Import failed");
        lines.set(0, "wrong");
        Files.write(input(day), lines);
        assertThatThrownBy(() -> runner.run(day)).hasMessageContaining("Import failed");
        assertThat(count(day)).isZero();
        assertThat(output(day)).doesNotExist();
        assertThat(jdbc.queryForObject("SELECT count(*) FROM t_batch_job_log WHERE target_date=? AND status='FAILED'",
                Integer.class, day)).isEqualTo(4);
    }

    @Test
    void archiveFailureReportsCommittedRowsAndCanBeRepaired() throws Exception {
        LocalDate day = LocalDate.of(2025, 1, 5);
        Files.write(input(day), rows(day, 3));
        Path partition = output(day).getParent();
        Files.createDirectories(partition.getParent());
        Files.writeString(partition, "block archive directory creation");
        assertThatThrownBy(() -> runner.run(day)).hasMessageContaining("Import failed");
        assertThat(count(day)).isEqualTo(300);
        assertThat(jdbc.queryForObject("""
                SELECT count(*) FROM t_batch_job_log WHERE target_date=? AND status='FAILED'
                AND records_processed=300 AND error_message IS NOT NULL
                """, Integer.class, day)).isEqualTo(1);
        Files.delete(partition);
        runner.run(day);
        assertThat(count(day)).isEqualTo(300);
        verifyArchive(day, 3);
    }

    @Test
    void concurrentRunForSameDayIsRejectedBeforeLaunch() throws Exception {
        LocalDate day = LocalDate.of(2025, 1, 6);
        try (var session = pg.getPostgresDatabase().getConnection(); var sql = session.createStatement()) {
            sql.execute("SELECT pg_advisory_lock(48201," + day.toEpochDay() + ")");
            assertThatThrownBy(() -> runner.run(day)).hasMessageContaining("Another import is active");
        }
        Files.write(input(day), rows(day, 4));
        runner.run(day);
        assertThat(count(day)).isEqualTo(300);
    }

    @Test
    void transientSerializationFailureRetriesChunk() throws Exception {
        LocalDate day = LocalDate.of(2025, 1, 4);
        Files.write(input(day), rows(day, 8));
        // nextval survives rollback. The third write of the first row succeeds.
        jdbc.execute("""
                CREATE SEQUENCE attempts;
                CREATE FUNCTION fail_twice() RETURNS trigger LANGUAGE plpgsql AS $$
                BEGIN
                  IF NEW.store_id=1 AND NEW.product_id=1 AND nextval('attempts') <> 3 THEN
                    RAISE EXCEPTION 'simulated serialization failure' USING ERRCODE = '40001';
                  END IF;
                  RETURN NEW;
                END $$;
                CREATE TRIGGER transient_write BEFORE INSERT ON t_sales_stage
                FOR EACH ROW EXECUTE FUNCTION fail_twice();
                """);
        try {
            runner.run(day);
            assertThat(jdbc.queryForObject("SELECT last_value FROM attempts", Integer.class)).isEqualTo(3);
            assertThat(count(day)).isEqualTo(300);
            verifyArchive(day, 8);
            // All attempts now fail. Retry must stop and must not replace the good version.
            Files.write(input(day), rows(day, 11));
            assertThatThrownBy(() -> runner.run(day)).hasMessageContaining("Import failed");
            assertThat(jdbc.queryForObject("SELECT last_value FROM attempts", Integer.class)).isEqualTo(6);
            verifyArchive(day, 8);
        } finally {
            jdbc.execute("DROP TRIGGER transient_write ON t_sales_stage");
        }
    }
}
