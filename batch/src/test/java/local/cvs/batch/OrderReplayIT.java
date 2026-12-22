package local.cvs.batch;

import java.nio.file.Files;
import java.nio.file.Path;
import java.time.LocalDate;
import java.util.concurrent.TimeUnit;

import io.zonky.test.db.postgres.embedded.EmbeddedPostgres;
import org.junit.jupiter.api.Test;

import static org.assertj.core.api.Assertions.assertThat;

/** Explicit integration test with the running Step 3 service and a disposable PostgreSQL database. */
class OrderReplayIT {
    @Test
    void packagedJobAgainstFastApi() throws Exception {
        var asOf = LocalDate.parse(System.getProperty("asOf", "2026-12-31"));
        var target = asOf.plusDays(1);
        var data = Path.of("../data").toAbsolutePath().normalize();
        var work = Files.createTempDirectory(Path.of("target"), "orders-").toAbsolutePath();
        System.out.println("Order replay directory: " + work);
        Files.createDirectories(work.resolve("daily"));
        for (int i = 0; i < 7; i++) {
            var file = "daily/" + asOf.minusDays(i) + ".csv";
            Files.copy(data.resolve(file), work.resolve(file));
        }
        try (var pg = EmbeddedPostgres.builder().setPort(0).start();
             var db = pg.getPostgresDatabase().getConnection(); var sql = db.createStatement()) {
            sql.execute(Files.readString(Path.of("../db/schema.sql")));
            sql.execute(Files.readString(Path.of("../db/seed.sql")).replace("/cvs-data", sqlPath(data)));
            String url = pg.getJdbcUrl("postgres", "postgres");
            run(work, url, "sales", asOf.minusDays(6), asOf);
            run(work, url, "orders", target, target);
            run(work, url, "orders", target, target);
            try (var rows = sql.executeQuery("""
                    SELECT count(*), min(order_date), sum(rule_based_qty), sum(ai_recommended_qty),
                           count(llm_reason_jp) FROM t_order_recommendation WHERE status='DRAFT'
                    """)) {
                rows.next();
                assertThat(rows.getInt(1)).isEqualTo(300);
                assertThat(rows.getDate(2).toLocalDate()).isEqualTo(target);
                System.out.printf("Drafts=%d target=%s rule=%d ai=%d reasons=%d%n",
                        rows.getInt(1), target, rows.getInt(3), rows.getInt(4), rows.getInt(5));
            }
            try (var logs = sql.executeQuery("""
                    SELECT status, records_processed FROM t_batch_job_log
                    WHERE job_name='orderRecommendationJob' ORDER BY job_execution_id
                    """)) {
                for (int changed : new int[]{300, 0}) {
                    assertThat(logs.next()).isTrue();
                    assertThat(logs.getString(1)).isEqualTo("SUCCESS");
                    assertThat(logs.getInt(2)).isEqualTo(changed);
                }
                assertThat(logs.next()).isFalse();
            }
            sql.execute("COPY (SELECT * FROM t_order_recommendation ORDER BY store_id, product_id) TO '"
                    + sqlPath(work) + "/orders.csv' WITH (FORMAT CSV, HEADER, ENCODING 'UTF8')");
            sql.execute("COPY (SELECT * FROM t_batch_job_log ORDER BY job_execution_id) TO '"
                    + sqlPath(work) + "/jobs.csv' WITH (FORMAT CSV, HEADER, ENCODING 'UTF8')");
        }
    }

    private String sqlPath(Path path) {
        return path.toString().replace('\\', '/').replace("'", "''");
    }

    private void run(Path work, String url, String job, LocalDate first, LocalDate last) throws Exception {
        Path log = work.resolve(job + ".log");
        Process p = new ProcessBuilder(Path.of(System.getProperty("java.home"), "bin", "java").toString(),
                "-jar", "target/cvs-batch.jar", "--spring.datasource.url=" + url,
                "--spring.datasource.username=postgres", "--spring.datasource.password=",
                "--cvs.data-dir=" + work, "--job=" + job, "--target-date=" + first, "--end-date=" + last)
                .redirectErrorStream(true).redirectOutput(ProcessBuilder.Redirect.appendTo(log.toFile())).start();
        try {
            assertThat(p.waitFor(100, TimeUnit.SECONDS)).as("CLI timeout: %s", log).isTrue();
            assertThat(p.exitValue()).as("CLI output: %s", log).isZero();
        } finally {
            if (p.isAlive()) p.destroyForcibly();
        }
    }
}
