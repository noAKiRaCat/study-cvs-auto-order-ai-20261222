package local.cvs.batch;

import java.math.BigDecimal;
import java.time.LocalDate;
import java.util.Locale;
import java.util.Set;

import org.springframework.batch.item.ItemProcessor;
import org.springframework.batch.item.file.transform.DelimitedLineTokenizer;
import org.springframework.batch.item.file.transform.FieldSet;

public class SaleProcessor implements ItemProcessor<SaleProcessor.Line, Sale> {
    record Line(int number, String text) {}
    static class InvalidSale extends RuntimeException {
        InvalidSale(Line line, Throwable cause) {
            super("Line " + line.number() + ": " + cause.getMessage(), cause);
        }
    }

    private final long executionId;
    private final LocalDate day;
    private final Set<Integer> stores;
    private final Set<Integer> products;
    private final DelimitedLineTokenizer tokenizer = new DelimitedLineTokenizer();

    SaleProcessor(long executionId, LocalDate day, Set<Integer> stores, Set<Integer> products) {
        this.executionId = executionId;
        this.day = day;
        this.stores = stores;
        this.products = products;
        tokenizer.setNames(Sale.COLUMNS.split(","));
    }

    @Override
    public Sale process(Line line) {
        try {
            FieldSet f = tokenizer.tokenize(line.text());
            require(LocalDate.parse(f.readString(0)).equals(day), "sales_date differs from target_date");
            int store = Integer.parseInt(f.readString(1));
            int product = Integer.parseInt(f.readString(2));
            require(stores.contains(store) && products.contains(product), "unknown store or product");
            int sold = Integer.parseInt(f.readString(3));
            int opening = Integer.parseInt(f.readString(4));
            int waste = Integer.parseInt(f.readString(5));
            boolean stockout = flag(f, 6);
            require(sold >= 0 && waste >= 0 && (long) sold + waste <= opening, "invalid inventory");
            require(!stockout || sold == opening, "stockout with unsold units");
            String weather = f.readString(7).toUpperCase(Locale.ROOT);
            require(Set.of("RAIN", "SUNNY", "CLOUDY").contains(weather), "invalid weather");
            BigDecimal high = temperature(f.readString(8));
            BigDecimal low = temperature(f.readString(9));
            require(high.compareTo(low) >= 0, "temp_max below temp_min");
            boolean weekend = flag(f, 10);
            require(weekend == (day.getDayOfWeek().getValue() >= 6), "incorrect weekend");
            return new Sale(executionId, day, store, product, sold, opening, waste,
                    stockout, weather, high, low, weekend, flag(f, 11), flag(f, 12));
        } catch (RuntimeException e) {
            throw new InvalidSale(line, e);
        }
    }

    private static boolean flag(FieldSet fields, int index) {
        return switch (fields.readString(index).toLowerCase(Locale.ROOT)) {
            case "true" -> true;
            case "false" -> false;
            default -> throw new IllegalArgumentException("invalid boolean at column " + (index + 1));
        };
    }

    private static BigDecimal temperature(String value) {
        require(value.matches("[+-]?\\d{1,3}(\\.\\d)?"), "invalid temperature");
        return new BigDecimal(value).setScale(1);
    }

    private static void require(boolean valid, String reason) {
        if (!valid) throw new IllegalArgumentException(reason);
    }
}
