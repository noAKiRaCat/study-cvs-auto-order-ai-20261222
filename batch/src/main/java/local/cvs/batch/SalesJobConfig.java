package local.cvs.batch;

import java.io.IOException;
import java.io.UncheckedIOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardOpenOption;
import java.time.LocalDate;
import java.util.Set;

import local.cvs.batch.SaleProcessor.InvalidSale;
import local.cvs.batch.SaleProcessor.Line;
import org.springframework.batch.core.Job;
import org.springframework.batch.core.SkipListener;
import org.springframework.batch.core.Step;
import org.springframework.batch.core.configuration.annotation.StepScope;
import org.springframework.batch.core.job.builder.JobBuilder;
import org.springframework.batch.core.repository.JobRepository;
import org.springframework.batch.core.step.builder.StepBuilder;
import org.springframework.batch.item.database.JdbcBatchItemWriter;
import org.springframework.batch.item.database.builder.JdbcBatchItemWriterBuilder;
import org.springframework.batch.item.file.FlatFileItemReader;
import org.springframework.batch.item.file.builder.FlatFileItemReaderBuilder;
import org.springframework.batch.repeat.RepeatStatus;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.ApplicationRunner;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.core.io.ClassPathResource;
import org.springframework.core.io.FileSystemResource;
import org.springframework.dao.TransientDataAccessException;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.datasource.init.ResourceDatabasePopulator;
import org.springframework.retry.backoff.ExponentialBackOffPolicy;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

@Configuration
public class SalesJobConfig {
    private final JobRepository repository;
    private final PlatformTransactionManager transactions;
    private final JdbcTemplate jdbc;
    private final Path root;

    SalesJobConfig(JobRepository repository, PlatformTransactionManager transactions,
                   JdbcTemplate jdbc, @Value("${cvs.data-dir}") Path root) {
        this.repository = repository;
        this.transactions = transactions;
        this.jdbc = jdbc;
        this.root = root;
    }

    @Bean
    ApplicationRunner initializeBatchTables() {
        // Serialize first startup and keep the framework's schema in sync with the pinned dependency.
        return args -> new TransactionTemplate(transactions).executeWithoutResult(status -> {
            jdbc.execute("SELECT pg_advisory_xact_lock(48200, 1)");
            var scripts = new ResourceDatabasePopulator();
            if (Boolean.TRUE.equals(jdbc.queryForObject(
                    "SELECT to_regclass('batch_job_instance') IS NULL", Boolean.class))) {
                scripts.addScript(new ClassPathResource("org/springframework/batch/core/schema-postgresql.sql"));
            }
            scripts.addScript(new ClassPathResource("stage.sql"));
            scripts.execute(jdbc.getDataSource());
        });
    }

    @Bean
    Job dailySalesJob(Step stageSales, Step publishSales, Step archiveSales, ExecutionLog log) {
        return new JobBuilder("dailySalesJob", repository).listener(log)
                .start(stageSales).next(publishSales).next(archiveSales).build();
    }

    @Bean
    @StepScope
    FlatFileItemReader<Line> salesReader(@Value("#{jobParameters['target_date']}") String day) {
        Path input = root.resolve("daily").resolve(day + ".csv");
        return new FlatFileItemReaderBuilder<Line>().name("dailyCsv")
                .resource(new FileSystemResource(input)).encoding("UTF-8")
                .strict(true).comments(new String[0]).linesToSkip(1)
                .skippedLinesCallback(header -> {
                    if (!Sale.COLUMNS.equals(header.replace("\uFEFF", "").strip())) {
                        throw new IllegalArgumentException("Unexpected header in " + input);
                    }
                })
                .lineMapper((text, number) -> new Line(number, text)).build();
    }

    @Bean
    @StepScope
    SaleProcessor saleProcessor(@Value("#{jobParameters['target_date']}") String day,
                                @Value("#{stepExecution.jobExecution.id}") long id) {
        var stores = jdbc.queryForList("SELECT store_id FROM m_store", Integer.class);
        var products = jdbc.queryForList("SELECT product_id FROM m_product", Integer.class);
        if (stores.isEmpty() || products.isEmpty()) {
            throw new IllegalStateException("Missing master data. Run db/seed.sql");
        }
        return new SaleProcessor(id, LocalDate.parse(day), Set.copyOf(stores), Set.copyOf(products));
    }

    @Bean
    JdbcBatchItemWriter<Sale> stageWriter() {
        return new JdbcBatchItemWriterBuilder<Sale>().dataSource(jdbc.getDataSource())
                .sql("INSERT INTO t_sales_stage (execution_id," + Sale.COLUMNS + ") " + """
                        VALUES (:executionId,:salesDate,:storeId,:productId,:salesQty,:stockStartQty,
                                :wasteQty,:stockoutFlag,:weather,:tempMax,:tempMin,:weekend,:holiday,:promo)
                        """)
                .beanMapped().build();
    }

    @Bean
    @StepScope
    SkipListener<Line, Sale> rejects(@Value("#{jobParameters['target_date']}") String day,
                                     @Value("#{stepExecution.jobExecution.id}") long id) {
        Path report = root.resolve("rejects").resolve(day + "-" + id + ".txt");
        return new SkipListener<>() {
            @Override
            public void onSkipInProcess(Line row, Throwable error) {
                try {
                    Files.createDirectories(report.getParent());
                    Files.writeString(report, error.getMessage() + "\t" + row.text() + "\n",
                            StandardOpenOption.CREATE, StandardOpenOption.APPEND);
                } catch (IOException e) {
                    throw new UncheckedIOException(e);
                }
            }
        };
    }

    @Bean
    Step stageSales(FlatFileItemReader<Line> reader, SaleProcessor processor, JdbcBatchItemWriter<Sale> writer,
                    SkipListener<Line, Sale> rejects, @Value("${cvs.chunk-size}") int chunkSize) {
        var backoff = new ExponentialBackOffPolicy();
        backoff.setInitialInterval(200);
        backoff.setMultiplier(2);
        return new StepBuilder("stageSales", repository)
                .<Line, Sale>chunk(chunkSize, transactions)
                .reader(reader).processor(processor).writer(writer)
                .faultTolerant()
                .retry(TransientDataAccessException.class).retryLimit(3).backOffPolicy(backoff)
                .skip(InvalidSale.class).skipLimit(300).listener(rejects)
                .build();
    }

    @Bean
    Step publishSales() {
        return new StepBuilder("publishSales", repository).tasklet((contribution, context) -> {
            var job = contribution.getStepExecution().getJobExecution();
            long skipped = job.getStepExecutions().stream().mapToLong(s -> s.getSkipCount()).sum();
            int expected = jdbc.queryForObject("SELECT count(*) FROM m_store CROSS JOIN m_product", Integer.class);
            int count = jdbc.queryForObject("SELECT count(*) FROM t_sales_stage WHERE execution_id=?",
                    Integer.class, job.getId());
            // Staging PK and FKs ensure a complete, unique store x product grid.
            if (skipped != 0 || expected == 0 || count != expected) {
                throw new IllegalStateException("Incomplete day: valid=" + count + ", expected=" + expected
                        + ", rejected=" + skipped + ", execution=" + job.getId());
            }
            int published = jdbc.update("INSERT INTO t_daily_sales (" + Sale.COLUMNS + ") SELECT "
                    + Sale.COLUMNS + """
                     FROM t_sales_stage WHERE execution_id=?
                     ON CONFLICT (sales_date, store_id, product_id) DO UPDATE SET
                     sales_qty=EXCLUDED.sales_qty, stock_start_qty=EXCLUDED.stock_start_qty,
                     waste_qty=EXCLUDED.waste_qty, stockout_flag=EXCLUDED.stockout_flag,
                     weather=EXCLUDED.weather, temp_max=EXCLUDED.temp_max, temp_min=EXCLUDED.temp_min,
                     is_weekend=EXCLUDED.is_weekend, is_holiday=EXCLUDED.is_holiday, is_promo=EXCLUDED.is_promo
                    """, job.getId());
            contribution.incrementWriteCount(published);
            return RepeatStatus.FINISHED;
        }, transactions).build();
    }

    @Bean
    Step archiveSales(ParquetArchive archive) {
        return new StepBuilder("archiveSales", repository).tasklet((contribution, context) -> {
            String day = contribution.getStepExecution().getJobParameters().getString("target_date");
            archive.export(LocalDate.parse(day));
            return RepeatStatus.FINISHED;
        }, transactions).build();
    }
}
