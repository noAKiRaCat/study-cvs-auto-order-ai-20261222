package local.cvs.batch;

import java.math.BigDecimal;
import java.time.LocalDate;

record Sale(long executionId, LocalDate salesDate, int storeId, int productId, int salesQty,
            int stockStartQty, int wasteQty, boolean stockoutFlag, String weather,
            BigDecimal tempMax, BigDecimal tempMin, boolean weekend, boolean holiday, boolean promo) {
    static final String COLUMNS = "sales_date,store_id,product_id,sales_qty,stock_start_qty,waste_qty,"
            + "stockout_flag,weather,temp_max,temp_min,is_weekend,is_holiday,is_promo";
}
