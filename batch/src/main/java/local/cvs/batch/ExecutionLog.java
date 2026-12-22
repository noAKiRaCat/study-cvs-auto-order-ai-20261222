package local.cvs.batch;

import java.time.Duration;
import java.time.LocalDate;
import java.time.LocalDateTime;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.batch.core.BatchStatus;
import org.springframework.batch.core.JobExecution;
import org.springframework.batch.core.JobExecutionListener;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;

@Component
public class ExecutionLog implements JobExecutionListener {
    private static final Logger log = LoggerFactory.getLogger(ExecutionLog.class);
    private final JdbcTemplate jdbc;

    ExecutionLog(JdbcTemplate jdbc) {
        this.jdbc = jdbc;
    }

    @Override
    public void beforeJob(JobExecution execution) {
        jdbc.update("""
                INSERT INTO t_batch_job_log(job_execution_id, job_name, target_date, status)
                VALUES (?, ?, ?, 'RUNNING')
                """, execution.getId(), execution.getJobInstance().getJobName(),
                LocalDate.parse(execution.getJobParameters().getString("target_date")));
    }

    @Override
    public void afterJob(JobExecution execution) {
        long rows = execution.getStepExecutions().stream()
                .filter(s -> s.getStatus() == BatchStatus.COMPLETED)
                .filter(s -> s.getStepName().equals("publishSales") || s.getStepName().equals("publishOrders"))
                .mapToLong(s -> s.getWriteCount()).sum();
        String status = execution.getStatus() == BatchStatus.COMPLETED ? "SUCCESS" : "FAILED";
        String error = execution.getAllFailureExceptions().stream().findFirst().map(e -> {
            Throwable cause = e;
            while (cause.getCause() != null) cause = cause.getCause();
            String detail = cause == e ? e.toString() : e + " | " + cause;
            return detail.substring(0, Math.min(detail.length(), 2000));
        }).orElse(null);
        long ms = Math.max(0, Duration.between(execution.getStartTime(), LocalDateTime.now()).toMillis());
        jdbc.update("""
                UPDATE t_batch_job_log SET status=?, records_processed=?, duration_ms=?, error_message=?
                WHERE job_execution_id=?
                """, status, rows, ms, error, execution.getId());
        if (execution.getJobInstance().getJobName().equals("dailySalesJob")) {
            jdbc.update("DELETE FROM t_sales_stage WHERE execution_id=?", execution.getId());
        }
        log.info("execution={} date={} status={} published={} durationMs={}", execution.getId(),
                execution.getJobParameters().getString("target_date"), status, rows, ms);
    }
}
