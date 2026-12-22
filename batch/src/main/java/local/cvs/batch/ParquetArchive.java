package local.cvs.batch;

import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardCopyOption;
import java.sql.DriverManager;
import java.time.LocalDate;

import org.springframework.beans.factory.annotation.Value;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;

@Component
public class ParquetArchive {
    private final JdbcTemplate jdbc;
    private final Path lake;

    ParquetArchive(JdbcTemplate jdbc, @Value("${cvs.data-dir}") Path root) {
        this.jdbc = jdbc;
        this.lake = root.resolve("lake/sales");
    }

    void export(LocalDate day) throws Exception {
        Path folder = Files.createDirectories(lake.resolve("date=" + day));
        Path target = folder.resolve("sales.parquet");
        Path temp = Files.createTempFile(folder, "sales-", ".part");
        try {
            write(day, temp);
            Files.move(temp, target, StandardCopyOption.ATOMIC_MOVE, StandardCopyOption.REPLACE_EXISTING);
        } finally {
            Files.deleteIfExists(temp);
        }
    }

    private void write(LocalDate day, Path temp) throws Exception {
        // Read published rows in a stable order. No runtime extension downloads or external service.
        String sql = "SELECT " + Sale.COLUMNS + " FROM t_daily_sales WHERE sales_date=? ORDER BY store_id,product_id";
        String path = temp.toAbsolutePath().toString().replace("'", "''");
        try (var db = DriverManager.getConnection("jdbc:duckdb:");
             var statement = db.createStatement()) {
            statement.execute("SET threads=2");
            statement.execute("""
                    CREATE TABLE sales (
                      sales_date DATE, store_id INTEGER, product_id INTEGER, sales_qty INTEGER,
                      stock_start_qty INTEGER, waste_qty INTEGER, stockout_flag BOOLEAN, weather VARCHAR,
                      temp_max DECIMAL(4,1), temp_min DECIMAL(4,1), is_weekend BOOLEAN,
                      is_holiday BOOLEAN, is_promo BOOLEAN)
                    """);
            try (var insert = db.prepareStatement("INSERT INTO sales VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)")) {
                jdbc.query(sql, rs -> {
                    int columns = rs.getMetaData().getColumnCount();
                    while (rs.next()) {
                        for (int i = 1; i <= columns; i++) insert.setObject(i, rs.getObject(i));
                        insert.addBatch();
                    }
                    return null;
                }, day);
                insert.executeBatch();
            }
            statement.execute("COPY sales TO '" + path + "' (FORMAT PARQUET, COMPRESSION ZSTD)");
        }
    }
}
