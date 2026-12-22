package local.cvs.batch;

import java.io.IOException;
import java.math.BigDecimal;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.time.Duration;
import java.time.LocalDate;
import java.util.Arrays;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;

import com.fasterxml.jackson.annotation.JsonProperty;
import com.fasterxml.jackson.databind.DeserializationFeature;
import com.fasterxml.jackson.databind.MapperFeature;
import com.fasterxml.jackson.databind.PropertyNamingStrategies;
import com.fasterxml.jackson.databind.json.JsonMapper;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.retry.support.RetryTemplate;
import org.springframework.stereotype.Component;

@Component
public class ForecastClient {
    record Key(int storeId, int productId) {}
    record Forecast(int storeId, int productId, int shelfLifeDays, int closingStock,
                    @JsonProperty("avg_7") BigDecimal avg7, BigDecimal aiPredictedSales,
                    boolean isPromo, String llmReasonJp) {}
    record Response(String asOfDate, String targetDate, String trainedThrough, List<Forecast> items) {}

    private static final Logger log = LoggerFactory.getLogger(ForecastClient.class);
    private final JsonMapper json = JsonMapper.builder()
            .propertyNamingStrategy(PropertyNamingStrategies.SNAKE_CASE)
            .disable(MapperFeature.ALLOW_COERCION_OF_SCALARS)
            .disable(DeserializationFeature.FAIL_ON_UNKNOWN_PROPERTIES)
            .disable(DeserializationFeature.ACCEPT_FLOAT_AS_INT)
            .enable(DeserializationFeature.FAIL_ON_NULL_FOR_PRIMITIVES)
            .enable(DeserializationFeature.FAIL_ON_MISSING_CREATOR_PROPERTIES)
            .enable(DeserializationFeature.FAIL_ON_TRAILING_TOKENS).build();
    private final HttpClient http = HttpClient.newBuilder().version(HttpClient.Version.HTTP_1_1)
            .connectTimeout(Duration.ofSeconds(2)).build();
    private final RetryTemplate retry = RetryTemplate.builder().maxAttempts(3)
            .exponentialBackoff(250, 2, 1000).retryOn(IOException.class).build();
    private final URI endpoint;
    private final Duration timeout;

    public ForecastClient(@Value("${cvs.predict-url}") URI endpoint,
                          @Value("${cvs.predict-timeout}") Duration timeout) {
        this.endpoint = endpoint;
        this.timeout = timeout;
    }

    Map<Key, Forecast> fetch(LocalDate asOf, String promoIds) throws Exception {
        List<Integer> promos = promoIds.isBlank() ? List.of() : Arrays.stream(promoIds.split(",", -1))
                .map(String::strip).map(Integer::valueOf).distinct().toList();
        String body = json.writeValueAsString(Map.of("as_of_date", asOf.toString(),
                "explain", true, "language", "ja", "promo_product_ids", promos));
        HttpRequest request = HttpRequest.newBuilder(endpoint).timeout(timeout)
                .header("Content-Type", "application/json")
                .POST(HttpRequest.BodyPublishers.ofString(body)).build();

        String raw = retry.execute(context -> {
            int attempt = context.getRetryCount() + 1;
            try {
                var response = send(request);
                int status = response.statusCode();
                if (status == 200) return response.body();
                String detail = response.body().strip().lines().findFirst().orElse("");
                String message = "FastAPI HTTP " + status + ": " + detail.substring(0, Math.min(400, detail.length()));
                if (status >= 500 || status == 408 || status == 429) throw new IOException(message);
                throw new IllegalStateException(message);
            } catch (IOException e) {
                log.warn("FastAPI asOf={} attempt={}/3 failed: {}", asOf, attempt, e.toString());
                throw new IOException("FastAPI request failed on attempt " + attempt + ": " + e, e);
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
                throw new IllegalStateException("FastAPI request interrupted", e);
            }
        });
        // A malformed 200 response is a contract error, not a transient transport failure.
        Response response = json.readValue(raw, Response.class);
        if (response == null || !asOf.toString().equals(response.asOfDate())
                || !asOf.plusDays(1).toString().equals(response.targetDate())
                || response.trainedThrough() == null || LocalDate.parse(response.trainedThrough()).isAfter(asOf)) {
            throw new IllegalArgumentException("Invalid forecast dates for " + asOf);
        }
        if (response.items() == null || response.items().isEmpty()) {
            throw new IllegalArgumentException("Empty forecast batch");
        }
        Map<Key, Forecast> forecasts = new HashMap<>();
        for (Forecast row : response.items()) {
            if (row == null || row.storeId() <= 0 || row.productId() <= 0 || row.closingStock() < 0
                    || row.shelfLifeDays() <= 0 || row.avg7() == null || row.avg7().signum() < 0
                    || row.isPromo() != promos.contains(row.productId()) || row.aiPredictedSales() == null
                    || row.aiPredictedSales().signum() < 0 || row.aiPredictedSales().scale() > 3
                    || row.aiPredictedSales().compareTo(BigDecimal.valueOf(1_000_000_000)) >= 0) {
                throw new IllegalArgumentException("Invalid forecast item: " + row);
            }
            var key = new Key(row.storeId(), row.productId());
            if (forecasts.put(key, row) != null) {
                throw new IllegalArgumentException("Duplicate forecast: " + key);
            }
        }
        log.info("FastAPI asOf={} trainedThrough={} forecasts={}", asOf, response.trainedThrough(), forecasts.size());
        return forecasts;
    }

    private HttpResponse<String> send(HttpRequest request) throws IOException, InterruptedException {
        // Bound the full response, even when the server sends headers but stalls mid-body.
        var pending = http.sendAsync(request, HttpResponse.BodyHandlers.ofString());
        try {
            return pending.get(timeout.toMillis(), TimeUnit.MILLISECONDS);
        } catch (TimeoutException e) {
            throw new IOException("FastAPI response timed out after " + timeout, e);
        } catch (ExecutionException e) {
            throw new IOException("FastAPI communication failed", e.getCause());
        } finally {
            if (!pending.isDone()) pending.cancel(true);
        }
    }
}
