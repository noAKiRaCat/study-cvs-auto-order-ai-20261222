package local.cvs.batch;

import java.math.BigDecimal;
import java.math.RoundingMode;

/** One morning delivery. Both methods share the same inventory and safety policy. */
final class OrderPolicy {
    private OrderPolicy() {}

    static int quantity(BigDecimal demand, BigDecimal stddev, int shelfLifeDays, int closingStock) {
        if (demand.signum() < 0 || stddev.signum() < 0 || shelfLifeDays < 1 || closingStock < 0) {
            throw new IllegalArgumentException("Invalid replenishment inputs");
        }
        int capPercent = switch (shelfLifeDays) {
            case 1 -> 5;
            case 2 -> 10;
            default -> 20;
        };
        BigDecimal cap = demand.multiply(BigDecimal.valueOf(capPercent, 2));
        BigDecimal safety = stddev.multiply(BigDecimal.valueOf(5, 1)).min(cap);
        // Closing stock is after waste. No single-day product can be carried overnight.
        int carry = shelfLifeDays == 1 ? 0 : closingStock;
        // PostgreSQL avg(80/7) * 1.05 can be 12.00000000000000003.
        // Remove division noise before rounding up to whole units.
        return demand.add(safety).subtract(BigDecimal.valueOf(carry))
                .max(BigDecimal.ZERO).setScale(9, RoundingMode.HALF_UP)
                .setScale(0, RoundingMode.CEILING).intValueExact();
    }
}
