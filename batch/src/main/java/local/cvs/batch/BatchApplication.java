package local.cvs.batch;

import java.time.LocalDate;

import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;

@SpringBootApplication
public class BatchApplication {
    public static void main(String[] args) throws Exception {
        try (var context = SpringApplication.run(BatchApplication.class, args)) {
            var env = context.getEnvironment();
            LocalDate first = LocalDate.parse(env.getRequiredProperty("target-date"));
            LocalDate last = LocalDate.parse(env.getProperty("end-date", first.toString()));
            if (last.isBefore(first)) {
                throw new IllegalArgumentException("--end-date must be >= --target-date");
            }
            var runner = context.getBean(DailyRunner.class);
            String job = env.getProperty("job", "sales");
            for (LocalDate day = first; !day.isAfter(last); day = day.plusDays(1)) {
                switch (job) {
                    case "sales" -> runner.run(day);
                    case "orders" -> runner.runOrders(day, env.getProperty("promo-product-ids", ""));
                    default -> throw new IllegalArgumentException("--job must be sales or orders");
                }
            }
        }
    }
}
