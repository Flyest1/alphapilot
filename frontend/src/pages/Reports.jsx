import { useEffect, useRef, useState } from "react";

import { api, isApiCacheFresh, readApiCache, reportHistoryPath } from "../api/client.js";
import {
  dataLimitedCount,
  isTechnicalOnlyReport,
  pickReportWithStrategies,
  reportTypeLabel,
  splitStrategiesByAssets,
} from "../api/reports.js";
import PerformancePanel from "../components/reports/PerformancePanel.jsx";
import ReportContent from "../components/reports/ReportContent.jsx";
import ReportDiff from "../components/reports/ReportDiff.jsx";
import ReportSelector from "../components/reports/ReportSelector.jsx";
import StrategyFilters from "../components/reports/StrategyFilters.jsx";
import Skeleton from "../components/Skeleton.jsx";
import StrategyTable from "../components/StrategyTable.jsx";
import { HORIZON_LABELS, MESSAGES } from "../constants/strings.js";
import { logsForReport } from "../utils/performanceLogs.js";
import { findPreviousReport } from "../utils/reportDiff.js";
import { filterStrategies, sortStrategies } from "../utils/strategyFilters.js";

const REPORT_TYPES = ["domestic", "global"];
const REPORTS_CACHE_MS = 5 * 60 * 1000;
const INITIAL_HISTORY_COUNT = 2;
const PAGE_SIZE = INITIAL_HISTORY_COUNT + 1;
const REPORT_JOB_STORAGE_KEY = "alphapilot_active_report_job";
const REPORT_JOB_CLIENT_TIMEOUT_MS = 30 * 60 * 1000;
const activeJobStatuses = new Set(["queued", "running"]);

function firstReportForType(latest, reports, type) {
  return latest[type] || reports.find((report) => report.report_type === type) || null;
}

function readStoredReportJob() {
  try {
    const stored = window.localStorage.getItem(REPORT_JOB_STORAGE_KEY);
    if (!stored) return null;
    const job = JSON.parse(stored);
    if (!activeJobStatuses.has(job?.status) || isReportJobClientStale(job)) {
      window.localStorage.removeItem(REPORT_JOB_STORAGE_KEY);
      return null;
    }
    return job;
  } catch (_error) {
    return null;
  }
}

function writeStoredReportJob(job) {
  if (!job || !activeJobStatuses.has(job.status) || isReportJobClientStale(job)) {
    window.localStorage.removeItem(REPORT_JOB_STORAGE_KEY);
    return;
  }
  window.localStorage.setItem(REPORT_JOB_STORAGE_KEY, JSON.stringify(job));
}

function reportJobUpdatedAtMs(job) {
  const timestamp = job?.updated_at || job?.created_at;
  if (!timestamp) return Date.now();
  const parsed = new Date(timestamp).getTime();
  return Number.isNaN(parsed) ? Date.now() : parsed;
}

function isReportJobClientStale(job) {
  return Date.now() - reportJobUpdatedAtMs(job) > REPORT_JOB_CLIENT_TIMEOUT_MS;
}

function isActiveReportJob(job) {
  return activeJobStatuses.has(job?.status) && !isReportJobClientStale(job);
}

function reportJobMessage(job) {
  if (!job) return "";
  if (job.status === "queued") {
    return `${reportTypeLabel(job.report_type)} 리포트 생성 요청을 접수했습니다. 기존 리포트는 계속 볼 수 있습니다.`;
  }
  if (job.status === "running") {
    return `${reportTypeLabel(job.report_type)} 리포트를 생성하는 중입니다. 완료되면 자동으로 새로고침됩니다.`;
  }
  if (job.status === "completed") {
    return `${reportTypeLabel(job.report_type)} 리포트 생성이 완료되었습니다.`;
  }
  if (job.status === "failed") {
    return `${reportTypeLabel(job.report_type)} 리포트 생성에 실패했습니다.`;
  }
  return job.message || "";
}

export default function Reports() {
  const cachedPages = REPORT_TYPES.map((type) => {
    const rows = readApiCache(reportHistoryPath(type, PAGE_SIZE), { maxAgeMs: REPORTS_CACHE_MS });
    return rows?.length <= PAGE_SIZE && rows.every((row) => row.report_type === type) ? rows : null;
  });
  const cachedReports = cachedPages.some(Boolean)
    ? cachedPages.flatMap((rows) => rows || [])
    : readApiCache("/api/reports", { maxAgeMs: REPORTS_CACHE_MS }) || [];
  const cachedLatest = cachedPages.some(Boolean)
    ? { domestic: cachedPages[0]?.[0], global: cachedPages[1]?.[0] }
    : readApiCache("/api/reports/latest", { maxAgeMs: REPORTS_CACHE_MS }) || {};
  const cachedAssets = readApiCache("/api/assets", { maxAgeMs: REPORTS_CACHE_MS }) || [];
  const cachedSettings = readApiCache("/api/settings", { maxAgeMs: REPORTS_CACHE_MS });
  const cachedSelected = pickReportWithStrategies(cachedLatest) || cachedReports[0] || null;
  const hasCachedData = Boolean(cachedSelected || cachedReports.length || cachedAssets.length);
  const [latest, setLatest] = useState(cachedLatest);
  const [reports, setReports] = useState(cachedReports);
  const [assets, setAssets] = useState(cachedAssets);
  const [performanceLogs, setPerformanceLogs] = useState([]);
  const [recommendationCycles, setRecommendationCycles] = useState([]);
  const [performanceDataLoaded, setPerformanceDataLoaded] = useState(false);
  const [isPerformanceLoading, setIsPerformanceLoading] = useState(false);
  const [performanceError, setPerformanceError] = useState("");
  const [settings, setSettings] = useState(cachedSettings);
  const [selectedSummary, setSelected] = useState(cachedSelected);
  const [selectedDetail, setSelectedDetail] = useState(null);
  const [detailError, setDetailError] = useState("");
  const [isDetailLoading, setIsDetailLoading] = useState(false);
  const selected = selectedDetail?.id === selectedSummary?.id ? selectedDetail : selectedSummary;
  const [activeType, setActiveType] = useState("domestic");
  const [strategyGroup, setStrategyGroup] = useState("owned");
  const [strategyFilter, setStrategyFilter] = useState("ALL");
  const [strategySort, setStrategySort] = useState("default");
  const [isLoading, setIsLoading] = useState(!hasCachedData);
  const [isRefreshing, setIsRefreshing] = useState(false);
  const [generationJob, setGenerationJob] = useState(readStoredReportJob);
  const [statusMessage, setStatusMessage] = useState("");
  const [error, setError] = useState("");
  const [historyCount, setHistoryCount] = useState(INITIAL_HISTORY_COUNT);
  const lastRefreshAt = useRef(0);
  // Focus/visibility listeners are registered once, so they read the current selection via a ref.
  const reportsRef = useRef(reports);
  reportsRef.current = reports;
  const selectedRef = useRef(selected);
  selectedRef.current = selected;
  const activeGenerationJob = isActiveReportJob(generationJob) ? generationJob : null;
  const generatingType = activeGenerationJob?.report_type || "";

  const historyRequest = useRef(0);
  const legacyHistory = useRef(null);
  const [loadingMore, setLoadingMore] = useState(false);
  const [historyError, setHistoryError] = useState("");
  const refreshSequence = useRef(0);
  function loadReports({ background = false, preferredReportId = "" } = {}) {
    const sequence = ++refreshSequence.current;
    ++historyRequest.current;
    setLoadingMore(false);
    setHistoryError("");
    lastRefreshAt.current = Date.now();
    setError("");
    if (background) {
      setIsRefreshing(true);
    } else {
      setIsLoading(true);
    }
    async function firstPages() {
      // During a rolling deployment the previous backend can return the whole array.
      const domestic = await api.reports.page("domestic", PAGE_SIZE);
      const ignoresMarketOrLimit = (rows, type) =>
        rows.length > PAGE_SIZE || rows.some((row) => row.report_type !== type);
      if (ignoresMarketOrLimit(domestic, "domestic")) return { history: domestic };
      const global = await api.reports.page("global", PAGE_SIZE);
      if (ignoresMarketOrLimit(global, "global")) return { history: global };
      return { domestic, global };
    }
    return Promise.all([firstPages(), api.assets.list(), api.settings.get()])
      .then(([pages, assetList, appSettings]) => {
        if (refreshSequence.current !== sequence) return;
        legacyHistory.current = pages.history || null;
        const [domestic, global] = REPORT_TYPES.map((type) =>
          pages.history
            ? pages.history.filter((row) => row.report_type === type).slice(0, PAGE_SIZE)
            : pages[type],
        );
        const latestReports = { domestic: domestic[0], global: global[0] };
        const reportList = [domestic, global].flatMap((page) => {
          if (page.length < PAGE_SIZE) return page;
          const previous = reportsRef.current.filter(
            (row) => row.report_type === page[0].report_type,
          );
          const overlap = previous.findIndex((row) => row.id === page.at(-1).id);
          return overlap < 0 ? page : [...page, ...previous.slice(overlap + 1)];
        });
        const initialReport = pickReportWithStrategies(latestReports) || reportList[0] || null;
        setLatest(latestReports);
        setReports(reportList);
        setAssets(assetList);
        setSettings(appSettings);
        const preferredReport =
          preferredReportId && reportList.find((report) => report.id === preferredReportId);
        const current = selectedRef.current;
        const nextReport =
          preferredReport ||
          (current && (reportList.find((report) => report.id === current.id) || current)) ||
          initialReport;
        setSelected(nextReport);
        if (nextReport) {
          setActiveType(nextReport.report_type);
          const marketRows = reportList.filter((row) => row.report_type === nextReport.report_type);
          const position = marketRows.findIndex((row) => row.id === nextReport.id);
          setHistoryCount((count) => Math.max(count, position + 1));
        }
      })
      .catch((err) => {
        if (sequence === refreshSequence.current) setError(err.message);
      })
      .finally(() => {
        if (sequence !== refreshSequence.current) return;
        setIsLoading(false);
        setIsRefreshing(false);
      });
  }

  function loadPerformanceData() {
    if (performanceDataLoaded || isPerformanceLoading) return Promise.resolve();

    const logsFresh = isApiCacheFresh("/api/performance-logs", REPORTS_CACHE_MS);
    const cyclesFresh = isApiCacheFresh("/api/recommendation-cycles", REPORTS_CACHE_MS);
    if (logsFresh && cyclesFresh) {
      setPerformanceLogs(
        readApiCache("/api/performance-logs", { maxAgeMs: REPORTS_CACHE_MS }) || [],
      );
      setRecommendationCycles(
        readApiCache("/api/recommendation-cycles", { maxAgeMs: REPORTS_CACHE_MS }) || [],
      );
      setPerformanceDataLoaded(true);
      setPerformanceError("");
      return Promise.resolve();
    }

    setIsPerformanceLoading(true);
    setPerformanceError("");
    return Promise.all([api.performanceLogs.list(), api.recommendationCycles.list()])
      .then(([performanceLogList, recommendationCycleList]) => {
        setPerformanceLogs(performanceLogList);
        setRecommendationCycles(recommendationCycleList);
        setPerformanceDataLoaded(true);
      })
      .catch((err) => setPerformanceError(err.message))
      .finally(() => setIsPerformanceLoading(false));
  }

  useEffect(() => {
    const cacheFresh =
      cachedPages.every(Boolean) &&
      REPORT_TYPES.every((type) =>
        isApiCacheFresh(reportHistoryPath(type, PAGE_SIZE), REPORTS_CACHE_MS),
      ) &&
      isApiCacheFresh("/api/assets", REPORTS_CACHE_MS) &&
      isApiCacheFresh("/api/settings", REPORTS_CACHE_MS);
    if (!cacheFresh) {
      loadReports({ background: hasCachedData });
    }

    function refreshOnReturn() {
      if (!document.hidden && Date.now() - lastRefreshAt.current > REPORTS_CACHE_MS) {
        loadReports({ background: true });
      }
    }

    window.addEventListener("focus", refreshOnReturn);
    document.addEventListener("visibilitychange", refreshOnReturn);
    return () => {
      window.removeEventListener("focus", refreshOnReturn);
      document.removeEventListener("visibilitychange", refreshOnReturn);
    };
    // 초기 로드와 포커스 복귀 리스너는 한 번만 등록한다.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    if (!selectedSummary?.id) return undefined;
    let cancelled = false;
    setDetailError("");
    setIsDetailLoading(true);
    api.reports
      .get(selectedSummary.id)
      .then((report) => {
        if (!cancelled) setSelectedDetail(report);
      })
      .catch((err) => {
        if (!cancelled) setDetailError(err.message);
      })
      .finally(() => {
        if (!cancelled) setIsDetailLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [selectedSummary]);

  useEffect(() => {
    if (!isActiveReportJob(generationJob)) return undefined;

    let cancelled = false;
    let finished = false;
    let intervalId = null;
    async function checkReportJob() {
      if (finished) return;
      try {
        const job = await api.reports.jobStatus(generationJob.job_id);
        if (cancelled || finished) return;
        setGenerationJob(job);
        writeStoredReportJob(job);
        if (job.status === "completed" || job.status === "failed") {
          // Stop polling before the (slow) reload so later ticks cannot start duplicate reloads.
          finished = true;
          window.clearInterval(intervalId);
        }
        if (job.status === "completed") {
          setStatusMessage(reportJobMessage(job));
          await loadReports({ background: true, preferredReportId: job.report_id });
          if (!cancelled) {
            setGenerationJob(null);
            writeStoredReportJob(null);
          }
        } else if (job.status === "failed") {
          setError(job.message || "리포트 생성에 실패했습니다.");
          setGenerationJob(null);
          writeStoredReportJob(null);
        }
      } catch (err) {
        if (!cancelled) {
          setError(err.message);
          if (isReportJobClientStale(generationJob)) {
            setGenerationJob(null);
            writeStoredReportJob(null);
          }
        }
      }
    }

    intervalId = window.setInterval(checkReportJob, 5000);
    checkReportJob();
    return () => {
      cancelled = true;
      window.clearInterval(intervalId);
    };
    // job id가 바뀔 때만 polling을 재시작한다.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [generationJob?.job_id]);

  const content = selected?.content || {};
  const filteredReports = reports.filter((report) => report.report_type === activeType);
  const visibleReports = filteredReports.slice(0, historyCount);
  const candidateHorizonLabel = HORIZON_LABELS[settings?.candidate_horizon] || "중기 20거래일";
  const strategies = content.asset_strategies || [];
  const { ownedStrategies, candidateStrategies } = splitStrategiesByAssets(strategies, assets);
  const latestSplit = splitStrategiesByAssets(
    latest[activeType]?.content?.asset_strategies || [],
    assets,
  );
  const selectedStrategyGroup =
    strategyGroup === "candidates" ? candidateStrategies : ownedStrategies;
  const reportPerformanceLogs = performanceDataLoaded
    ? logsForReport(performanceLogs, selected?.id)
    : [];
  const filteredStrategies = sortStrategies(
    filterStrategies(selectedStrategyGroup, strategyFilter),
    strategySort,
    reportPerformanceLogs,
  );
  const previousReport = findPreviousReport(selected, reports);
  const selectedTickers = new Set(strategies.map((strategy) => strategy.ticker));
  const selectedPerformanceLogs = reportPerformanceLogs.filter((row) =>
    selectedTickers.has(row.ticker),
  );
  const selectedRecommendationCycles = recommendationCycles.filter((row) =>
    selectedTickers.has(row.ticker),
  );

  function changeStrategySort(nextSort) {
    setStrategySort(nextSort);
    if (nextSort === "return20d" && !performanceDataLoaded && !isPerformanceLoading) {
      loadPerformanceData();
    }
  }

  async function showMore() {
    const nextCount = historyCount + INITIAL_HISTORY_COUNT;
    if (filteredReports.length > nextCount) {
      setHistoryCount(nextCount);
      return;
    }
    const request = ++historyRequest.current;
    setLoadingMore(true);
    setHistoryError("");
    try {
      const next = legacyHistory.current
        ? legacyHistory.current
            .filter((row) => row.report_type === activeType)
            .slice(historyCount, historyCount + PAGE_SIZE)
        : await api.reports.page(activeType, PAGE_SIZE, visibleReports.at(-1));
      if (request !== historyRequest.current) return;
      setReports((rows) => [
        ...rows.filter((row) => row.report_type !== activeType),
        ...visibleReports,
        ...next,
      ]);
      setHistoryCount(nextCount);
    } catch (err) {
      if (request === historyRequest.current) setHistoryError(err.message);
    } finally {
      if (request === historyRequest.current) setLoadingMore(false);
    }
  }

  function selectType(type) {
    ++historyRequest.current;
    setLoadingMore(false);
    setHistoryError("");
    setActiveType(type);
    setHistoryCount(INITIAL_HISTORY_COUNT);
    setSelected(firstReportForType(latest, reports, type));
  }

  async function generateManualReport(type) {
    const confirmed = window.confirm(
      `${reportTypeLabel(type)} 리포트를 생성할까요? 외부 시세, 뉴스, OpenAI 호출 때문에 시간이 걸릴 수 있습니다.`,
    );
    if (!confirmed) return;
    setError("");
    setStatusMessage("");
    try {
      const job = await api.reports.generate(type);
      setGenerationJob(job);
      writeStoredReportJob(job);
      setActiveType(type);
    } catch (err) {
      setError(err.message);
    }
  }

  function clearGenerationStatus() {
    setGenerationJob(null);
    setStatusMessage("");
    writeStoredReportJob(null);
  }

  return (
    <section className="page">
      <header className="page-header">
        <div>
          <h1>리포트</h1>
          <p>국내/글로벌 시장 리포트와 자산별 리스크 관리 전략을 확인합니다.</p>
        </div>
        <div className="header-actions">
          {REPORT_TYPES.map((type) => (
            <button
              disabled={Boolean(generatingType)}
              key={type}
              type="button"
              onClick={() => generateManualReport(type)}
            >
              {generatingType === type
                ? `${reportTypeLabel(type)} 생성 중`
                : `${reportTypeLabel(type)} 리포트 생성`}
            </button>
          ))}
        </div>
      </header>
      {(error || detailError) && (
        <div className="notice notice-with-action">
          <span className="alert">{error || detailError}</span>
          <button
            type="button"
            onClick={() => {
              if (error) loadReports();
              else setSelected((current) => ({ ...current }));
            }}
          >
            다시 시도
          </button>
        </div>
      )}
      {statusMessage && <p className="notice">{statusMessage}</p>}
      {activeGenerationJob && (
        <div className="notice notice-with-action">
          <span>{reportJobMessage(activeGenerationJob)}</span>
          <button type="button" onClick={clearGenerationStatus}>
            생성 상태 초기화
          </button>
        </div>
      )}
      {isLoading && <Skeleton label={MESSAGES.loadingReports} lines={4} />}
      {isRefreshing && <p className="field-hint">{MESSAGES.refreshing}</p>}
      {isDetailLoading && <p className="field-hint">선택한 리포트 상세를 불러오고 있습니다.</p>}

      <ReportSelector
        activeType={activeType}
        filteredReports={filteredReports}
        isLoading={isLoading}
        latest={latest}
        latestSplit={latestSplit}
        selected={selected}
        visibleReports={visibleReports}
        onSelectReport={setSelected}
        onSelectType={selectType}
        onShowMore={showMore}
        loadingMore={loadingMore || isRefreshing || isLoading}
        historyError={historyError}
      />

      <ReportContent
        candidateCount={candidateStrategies.length}
        dataLimitedCountValue={dataLimitedCount(selected)}
        ownedCount={ownedStrategies.length}
        performanceLogs={reportPerformanceLogs}
        performanceDataLoaded={performanceDataLoaded}
        selected={selected}
        technicalOnly={isTechnicalOnlyReport(selected)}
      />

      <ReportDiff previous={previousReport} selected={selected} />

      <section className="panel">
        <div className="section-heading">
          <div>
            <h2>자산별 전략</h2>
            <p>추가 후보는 {candidateHorizonLabel} 목표 기준으로 선별합니다.</p>
          </div>
          <div className="inline-metrics">
            <span>{ownedStrategies.length}개 보유</span>
            <span>{candidateStrategies.length}개 후보</span>
            {performanceDataLoaded ? (
              <span>성과 연결됨</span>
            ) : (
              <button
                className="secondary-action compact-action"
                disabled={isPerformanceLoading}
                type="button"
                onClick={loadPerformanceData}
              >
                {isPerformanceLoading ? "성과 연결 중" : "성과 데이터 연결"}
              </button>
            )}
          </div>
        </div>
        {isLoading ? (
          <Skeleton label={MESSAGES.loadingStrategies} />
        ) : (
          <>
            <StrategyFilters
              strategyFilter={strategyFilter}
              strategyGroup={strategyGroup}
              strategySort={strategySort}
              onFilterChange={setStrategyFilter}
              onGroupChange={setStrategyGroup}
              onSortChange={changeStrategySort}
            />
            <StrategyTable
              inputsByTicker={selected?.report_inputs?.tickers}
              performanceLogs={reportPerformanceLogs}
              strategies={filteredStrategies}
            />
          </>
        )}
      </section>

      <PerformancePanel
        cycles={selectedRecommendationCycles}
        error={performanceError}
        isLoaded={performanceDataLoaded}
        isLoading={isPerformanceLoading}
        logs={selectedPerformanceLogs}
        selectedTickerCount={selectedTickers.size}
        onLoad={loadPerformanceData}
      />
    </section>
  );
}
