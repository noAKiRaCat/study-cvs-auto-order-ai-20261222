package local.cvs.batch;

import java.nio.file.Files;
import java.nio.file.Path;
import java.sql.DriverManager;
import java.time.LocalDate;

import io.zonky.test.db.postgres.embedded.EmbeddedPostgres;
import org.junit.jupiter.api.Test;

import static org.assertj.core.api.Assertions.assertThat;

/** Optional end-to-end check of the packaged CLI and the Step 1 dataset. */
class ReplayIT {
    @Test
    void compareDatabaseAndParquetToSource() throws Exception {
        int days = Integer.getInteger("days", 2);
        assertThat(days).isBetween(1, 730);
        LocalDate first = LocalDate.of(2025, 1, 1);
        LocalDate last = first.plusDays(days - 1);
        Path data = Path.of("../data").toAbsolutePath().normalize();
        Path work = Files.createTempDirectory(Path.of("target"), "replay-").toAbsolutePath();
        System.out.println("Replay folder: " + work);
        Files.createDirectory(work.resolve("daily"));
        for (int d = 0; d < days; d++) {
            String csv = "daily/" + first.plusDays(d) + ".csv";
            Files.copy(data.resolve(csv), work.resolve(csv));
        }
        try (var pg = EmbeddedPostgres.builder().setPort(0).start();
             var conn = pg.getPostgresDatabase().getConnection(); var stmt = conn.createStatement()) {
            stmt.execute(Files.readString(Path.of("../db/schema.sql")));
            stmt.execute(Files.readString(Path.of("../db/seed.sql")).replace("/cvs-data", sqlPath(data)));
            String url = pg.getJdbcUrl("postgres", "postgres");
            runJar(work, url, first, last);
            runJar(work, url, first, first);
            stmt.execute("CREATE TEMP TABLE expected (LIKE t_daily_sales INCLUDING ALL)");
            stmt.execute("COPY expected FROM '" + sqlPath(data)
                    + "/history/t_daily_sales.csv' WITH (FORMAT CSV, HEADER MATCH)");
            stmt.execute("DELETE FROM expected WHERE sales_date > DATE '" + last + "'");
            try (var rs = stmt.executeQuery("""
                    SELECT (SELECT count(*) FROM t_daily_sales),
                           (SELECT count(*) FROM t_batch_job_log WHERE status='SUCCESS' AND records_processed=300),
                           (SELECT count(*) FROM (TABLE expected EXCEPT ALL TABLE t_daily_sales) diff)
                    """)) {
                rs.next();
                assertThat(rs.getInt(1)).isEqualTo(days * 300);
                assertThat(rs.getInt(2)).isEqualTo(days + 1);
                assertThat(rs.getInt(3)).isZero();
            }
            try (var duck = DriverManager.getConnection("jdbc:duckdb:"); var check = duck.createStatement()) {
                check.execute("SET threads=2");
                check.execute("CREATE VIEW actual AS SELECT * FROM read_parquet('" + sqlPath(work)
                        + "/lake/sales/*/*.parquet', hive_partitioning=false)");
                check.execute("CREATE VIEW expected AS SELECT * FROM read_csv('" + sqlPath(data)
                        + "/history/t_daily_sales.csv', header=true) WHERE sales_date <= DATE '" + last + "'");
                try (var rs = check.executeQuery("""
                        SELECT (SELECT count(*) FROM actual),
                               (SELECT count(*) FROM (TABLE expected EXCEPT ALL TABLE actual) diff)
                        """)) {
                    rs.next();
                    assertThat(rs.getInt(1)).isEqualTo(days * 300);
                    assertThat(rs.getInt(2)).isZero();
                }
            }
            System.out.printf("Verified %d rows, %d successful executions, PostgreSQL and Parquet match CSV.%n",
                    days * 300, days + 1);
        }
    }

    private static String sqlPath(Path path) {
        return path.toString().replace('\\', '/').replace("'", "''");
    }

    private void runJar(Path work, String url, LocalDate first, LocalDate last) throws Exception {
        Path log = work.resolve("run-to-" + last + ".log");
        var process = new ProcessBuilder(Path.of(System.getProperty("java.home"), "bin", "java").toString(),
                "-Xmx384m", "-jar", "target/cvs-batch.jar", "--spring.datasource.url=" + url,
                "--spring.datasource.username=postgres", "--spring.datasource.password=",
                "--cvs.data-dir=" + work, "--target-date=" + first, "--end-date=" + last)
                .redirectErrorStream(true).redirectOutput(ProcessBuilder.Redirect.appendTo(log.toFile())).start();
        assertThat(process.waitFor()).as("CLI output: %s", log).isZero();
    }
}
