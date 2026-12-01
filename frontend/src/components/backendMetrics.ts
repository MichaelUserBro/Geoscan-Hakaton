import { apiClient, type BackendMetricsResponse } from "../services/api";

const POLL_INTERVAL_MS = 2_500;
const REQUEST_TIMEOUT_MS = 5_000;
const noSample = "—";
const countFormat = new Intl.NumberFormat("ru-RU");
const latencyFormat = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 2 });
const shareFormat = new Intl.NumberFormat("ru-RU", { style: "percent", maximumFractionDigits: 1 });

function metricRows(rows: ReadonlyArray<readonly [string, string]>): HTMLDListElement {
  const list = document.createElement("dl");
  list.className = "backend-metrics-rows";
  for (const [label, value] of rows) {
    const term = document.createElement("dt");
    const description = document.createElement("dd");
    term.textContent = label;
    description.textContent = value;
    list.append(term, description);
  }
  return list;
}

function renderMetrics(container: HTMLElement, metrics: BackendMetricsResponse): void {
  const cacheLookups = metrics.cache_hits + metrics.cache_misses;
  const cache = metricRows([
    ["Попадания в кеш", countFormat.format(metrics.cache_hits)],
    ["Промахи кеша", countFormat.format(metrics.cache_misses)],
    ["Доля попаданий", cacheLookups > 0 ? shareFormat.format(metrics.cache_hits / cacheLookups) : noSample],
  ]);
  const latencyTitle = document.createElement("h2");
  latencyTitle.textContent = "Серверная задержка обработки тайлов, мс";
  const formatLatency = (value: number | null) =>
    metrics.sample_count === 0 || value === null ? noSample : latencyFormat.format(value);
  const latency = metricRows([
    ["p50", formatLatency(metrics.latency_p50_ms)],
    ["p95", formatLatency(metrics.latency_p95_ms)],
  ]);
  container.replaceChildren(cache, latencyTitle, latency);
}

export function mountBackendMetrics(panel: HTMLDetailsElement): () => void {
  const content = document.createElement("div");
  content.className = "backend-metrics-content";
  const status = document.createElement("p");
  status.setAttribute("role", "status");
  status.textContent = "Проверка метрик…";
  const results = document.createElement("div");
  const retry = document.createElement("button");
  retry.type = "button";
  retry.textContent = "Проверить снова";
  retry.hidden = true;
  content.append(status, results, retry);
  panel.append(content);

  const lifetime = new AbortController();
  let interval: number | undefined;
  let pending = false;

  function stopPolling(): void {
    window.clearInterval(interval);
    interval = undefined;
  }

  async function checkMetrics(): Promise<void> {
    if (pending || lifetime.signal.aborted) return;
    pending = true;
    retry.disabled = true;
    const request = new AbortController();
    const timeout = window.setTimeout(() => request.abort(), REQUEST_TIMEOUT_MS);
    const cancel = () => {
      window.clearTimeout(timeout);
      request.abort();
    };
    lifetime.signal.addEventListener("abort", cancel, { once: true });

    try {
      const metrics = await apiClient.getMetrics(request.signal);
      if (lifetime.signal.aborted) return;
      renderMetrics(results, metrics);
      status.hidden = true;
      retry.hidden = true;
      interval ??= window.setInterval(() => void checkMetrics(), POLL_INTERVAL_MS);
    } catch {
      if (lifetime.signal.aborted) return;
      stopPolling();
      results.replaceChildren();
      status.textContent = "Недоступно";
      status.hidden = false;
      retry.hidden = false;
    } finally {
      window.clearTimeout(timeout);
      lifetime.signal.removeEventListener("abort", cancel);
      pending = false;
      retry.disabled = false;
    }
  }

  retry.addEventListener("click", () => {
    status.textContent = "Проверка метрик…";
    void checkMetrics();
  }, { signal: lifetime.signal });
  void checkMetrics();

  return () => {
    stopPolling();
    lifetime.abort();
    content.remove();
    panel.open = false;
  };
}
