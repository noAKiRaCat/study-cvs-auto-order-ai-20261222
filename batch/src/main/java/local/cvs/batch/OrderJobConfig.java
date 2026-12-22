package local.cvs.batch;

import org.springframework.batch.core.Job;
import org.springframework.batch.core.Step;
import org.springframework.batch.core.job.builder.JobBuilder;
import org.springframework.batch.core.repository.JobRepository;
import org.springframework.batch.core.step.builder.StepBuilder;
import org.springframework.batch.repeat.RepeatStatus;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.TransactionDefinition;
import org.springframework.transaction.interceptor.DefaultTransactionAttribute;

@Configuration
class OrderJobConfig {
    @Bean
    Job orderRecommendationJob(JobRepository repository, Step fetchForecast, Step publishOrders, ExecutionLog log) {
        return new JobBuilder("orderRecommendationJob", repository).listener(log)
                .start(fetchForecast).next(publishOrders).build();
    }

    @Bean
    Step fetchForecast(JobRepository repository, PlatformTransactionManager tx, OrderRun run) {
        // TaskletStep consults rollbackOn even without a transaction. Propagate checked
        // HTTP/JSON errors too, or the tasklet would repeat beyond the HTTP retry limit.
        var noTransaction = new DefaultTransactionAttribute(TransactionDefinition.PROPAGATION_NOT_SUPPORTED) {
            @Override
            public boolean rollbackOn(Throwable error) {
                return true;
            }
        };
        return new StepBuilder("fetchForecast", repository).tasklet((contribution, context) -> {
            run.fetch();
            return RepeatStatus.FINISHED;
        }, tx).transactionAttribute(noTransaction).build();
    }

    @Bean
    Step publishOrders(JobRepository repository, PlatformTransactionManager tx, OrderRun run) {
        return new StepBuilder("publishOrders", repository).tasklet((contribution, context) -> {
            contribution.incrementWriteCount(run.publish());
            return RepeatStatus.FINISHED;
        }, tx).build();
    }
}
