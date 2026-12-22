package local.cvs.batch;

import java.math.BigDecimal;
import java.time.LocalDate;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Map;

import local.cvs.batch.ForecastClient.Forecast;
import local.cvs.batch.ForecastClient.Key;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.batch.core.configuration.annotation.JobScope;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;

/** One in-memory forecast batch per execution. A rerun always obtains a fresh API response. */
@Component
@JobScope
public class OrderRun {
    private static final Logger log = LoggerFactory.getLogger(OrderRun.class);
    private static final String FACTS = """
            WITH recent AS (
                SELECT store_id, product_id, count(*) AS days, avg(sales_qty) AS mean,
                       stddev_pop(sales_qty) AS deviation,
                       max(stock_start_qty - sales_qty - waste_qty) FILTER (WHERE sales_date = ?) AS closing
                FROM t_daily_sales WHERE sales_date BETWEEN ? AND ?
                GROUP BY store_id, product_id
            )
            SELECT s.store_id, p.product_id, p.shelf_life_days, r.days, r.mean, r.deviation, r.closing
            FROM m_store s CROSS JOIN m_product p
            LEFT JOIN recent r ON r.store_id = s.store_id AND r.product_id = p.product_id
            ORDER BY s.store_id, p.product_id
            """;
    private static final String UPSERT = """
            INSERT INTO t_order_recommendation AS old
                (order_date, store_id, product_id, rule_based_qty, ai_predicted_sales,
                 ai_recommended_qty, llm_reason_jp, status)
            VALUES (?, ?, ?, ?, ?, ?, ?, 'DRAFT')
            ON CONFLICT (order_date, store_id, product_id) DO UPDATE SET
                rule_based_qty = excluded.rule_based_qty,
                ai_predicted_sales = excluded.ai_predicted_sales,
                ai_recommended_qty = excluded.ai_recommended_qty,
                llm_reason_jp = excluded.llm_reason_jp
            WHERE old.status = 'DRAFT'
              AND (old.rule_based_qty, old.ai_predicted_sales, old.ai_recommended_qty, old.llm_reason_jp)
                 IS DISTINCT FROM
                  (excluded.rule_based_qty, excluded.ai_predicted_sales, excluded.ai_recommended_qty, excluded.llm_reason_jp)
            """;

    private record Facts(Key key, int life, int days, BigDecimal mean, BigDecimal deviation, int closing) {}

    private final JdbcTemplate jdbc;
    private final ForecastClient client;
    private final LocalDate asOf;
    private final String promos;
    private Map<Key, Forecast> forecasts;

    public OrderRun(JdbcTemplate jdbc, ForecastClient client,
                    @Value("#{jobParameters['as_of_date']}") String asOf,
                    @Value("#{jobParameters['promo_ids']}") String promos) {
        this.jdbc = jdbc;
        this.client = client;
        this.asOf = LocalDate.parse(asOf);
        this.promos = promos;
    }

    public void fetch() throws Exception {
        forecasts = client.fetch(asOf, promos);
    }

    public int publish() {
        var facts = jdbc.query(FACTS, (rs, i) -> new Facts(
                new Key(rs.getInt("store_id"), rs.getInt("product_id")), rs.getInt("shelf_life_days"),
                rs.getInt("days"), rs.getBigDecimal("mean"), rs.getBigDecimal("deviation"), rs.getInt("closing")),
                asOf, asOf.minusDays(6), asOf);
        if (facts.isEmpty() || facts.size() != forecasts.size()) {
            throw new IllegalStateException("Forecast coverage: expected " + facts.size() + ", got " + forecasts.size());
        }
        var orders = new ArrayList<Object[]>(facts.size());
        for (Facts f : facts) {
            var forecast = forecasts.get(f.key());
            if (forecast == null) throw new IllegalStateException("Missing forecast for " + f.key());
            if (f.days() != 7) throw new IllegalStateException("Need 7 sales days through " + asOf + " for " + f.key());
            // Python rounds avg_7 to three decimal places. Reject mixed DB / Parquet snapshots.
            if (f.closing() != forecast.closingStock() || f.life() != forecast.shelfLifeDays()
                    || f.mean().subtract(forecast.avg7()).abs().compareTo(new BigDecimal("0.0005")) > 0) {
                throw new IllegalStateException("PostgreSQL / FastAPI data mismatch for " + f.key() + " on " + asOf);
            }
            int rule = OrderPolicy.quantity(f.mean(), f.deviation(), f.life(), f.closing());
            int ai = OrderPolicy.quantity(forecast.aiPredictedSales(), f.deviation(), f.life(), f.closing());
            orders.add(new Object[]{asOf.plusDays(1), f.key().storeId(), f.key().productId(), rule,
                    forecast.aiPredictedSales(), ai, forecast.llmReasonJp()});
        }
        int written = Arrays.stream(jdbc.batchUpdate(UPSERT, orders)).sum();
        log.info("Order date={} checked={} changed={} unchangedOrApproved={}",
                asOf.plusDays(1), orders.size(), written, orders.size() - written);
        return written;
    }
}
