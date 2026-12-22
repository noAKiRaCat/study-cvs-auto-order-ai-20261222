package local.cvs.batch;

import java.sql.Connection;
import java.time.LocalDate;
import java.util.UUID;

import javax.sql.DataSource;

import org.springframework.batch.core.BatchStatus;
import org.springframework.batch.core.Job;
import org.springframework.batch.core.JobExecution;
import org.springframework.batch.core.JobParametersBuilder;
import org.springframework.batch.core.launch.JobLauncher;
import org.springframework.beans.factory.annotation.Qualifier;
import org.springframework.stereotype.Service;

@Service
public class DailyRunner {
    private final DataSource dataSource;
    private final JobLauncher launcher;
    private final Job dailySalesJob;
    private final Job orderRecommendationJob;

    public DailyRunner(DataSource dataSource, JobLauncher launcher,
                       @Qualifier("dailySalesJob") Job dailySalesJob,
                       @Qualifier("orderRecommendationJob") Job orderRecommendationJob) {
        this.dataSource = dataSource;
        this.launcher = launcher;
        this.dailySalesJob = dailySalesJob;
        this.orderRecommendationJob = orderRecommendationJob;
    }

    public JobExecution run(LocalDate day) throws Exception {
        return launch(dailySalesJob, day, day, new JobParametersBuilder());
    }

    public JobExecution runOrders(LocalDate target, String promoIds) throws Exception {
        // Share the sales-day lock with ETL so it cannot replace T while computing T+1.
        LocalDate asOf = target.minusDays(1);
        return launch(orderRecommendationJob, target, asOf, new JobParametersBuilder()
                .addString("as_of_date", asOf.toString()).addString("promo_ids", promoIds));
    }

    private JobExecution launch(Job job, LocalDate day, LocalDate lockDay, JobParametersBuilder builder)
            throws Exception {
        var params = builder
                .addString("target_date", day.toString())
                .addString("run_id", UUID.randomUUID().toString())
                .toJobParameters();
        // A session lock spans all chunk commits and the final filesystem operation.
        try (Connection session = dataSource.getConnection()) {
            if (!lock(session, lockDay, true)) {
                throw new IllegalStateException("Another import is active or orders are running for " + lockDay);
            }
            try {
                JobExecution result = launcher.run(job, params);
                if (result.getStatus() != BatchStatus.COMPLETED) {
                    String action = job == dailySalesJob ? "Import" : "Order recommendation";
                    throw new IllegalStateException(action + " failed for " + day + ", execution=" + result.getId(),
                            result.getAllFailureExceptions().stream().findFirst().orElse(null));
                }
                return result;
            } finally {
                lock(session, lockDay, false);
            }
        }
    }

    private boolean lock(Connection connection, LocalDate day, boolean acquire) throws Exception {
        String sql = acquire ? "SELECT pg_try_advisory_lock(48201, ?)" : "SELECT pg_advisory_unlock(48201, ?)";
        try (var statement = connection.prepareStatement(sql)) {
            statement.setInt(1, Math.toIntExact(day.toEpochDay()));
            try (var result = statement.executeQuery()) {
                result.next();
                return result.getBoolean(1);
            }
        }
    }
}
