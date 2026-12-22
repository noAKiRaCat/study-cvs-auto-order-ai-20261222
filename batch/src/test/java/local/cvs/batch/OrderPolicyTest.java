package local.cvs.batch;

import java.math.BigDecimal;

import org.junit.jupiter.api.Test;
import static org.assertj.core.api.Assertions.assertThat;

class OrderPolicyTest {
    @Test
    void capByShelfLifeAndSubtractOnlySellableStock() {
        var demand = BigDecimal.valueOf(20);
        var volatility = BigDecimal.valueOf(16);
        assertThat(OrderPolicy.quantity(demand, volatility, 1, 3)).isEqualTo(21);
        assertThat(OrderPolicy.quantity(demand, volatility, 2, 3)).isEqualTo(19);
        assertThat(OrderPolicy.quantity(demand, volatility, 7, 3)).isEqualTo(21);
        assertThat(OrderPolicy.quantity(demand, volatility, 7, 30)).isZero();
        assertThat(OrderPolicy.quantity(BigDecimal.ZERO, volatility, 7, 0)).isZero();
    }

    @Test
    void repeatingSevenDayAverageMustNotCreateAnExtraUnit() {
        var mean = new BigDecimal("11.4285714285714286");
        assertThat(OrderPolicy.quantity(mean, BigDecimal.TEN, 1, 0)).isEqualTo(12);
        assertThat(OrderPolicy.quantity(new BigDecimal("11.429"), BigDecimal.TEN, 1, 0)).isEqualTo(13);
    }

    @Test
    void roundUpOnceAfterApplyingHalfStandardDeviation() {
        assertThat(OrderPolicy.quantity(new BigDecimal("10.1"), new BigDecimal("1.5"), 3, 2)).isEqualTo(9);
        assertThat(OrderPolicy.quantity(new BigDecimal("10.5"), new BigDecimal("1.5"), 3, 2)).isEqualTo(10);
    }
}
