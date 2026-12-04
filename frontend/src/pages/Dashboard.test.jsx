import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import Dashboard from "./Dashboard.jsx";

function summary(id, strategies = []) {
  return { id, report_type: id, content: { asset_strategies: strategies } };
}

const strategy = { ticker: "AAPL", name: "Apple", action: "HOLD", confidence: 60 };
const detail = {
  ...summary("global", [strategy]),
  report_inputs: {
    asset_events: {
      events: [
        { ticker: "AAPL", event_type: "earnings", label: "검증 실적 일정", date: "2026-12-10" },
      ],
    },
    tickers: { AAPL: { provider: "saved-provider", last_trading_date: "2026-12-03" } },
  },
};

function serve(reports) {
  const paths = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url) => {
      const { pathname, search } = new URL(url);
      const path = pathname + search;
      paths.push(path);
      const common = {
        "/api/assets": [{ ticker: "AAPL" }],
        "/api/portfolio/summary": {},
        "/api/performance-logs?report_id=global": [
          { ticker: "AAPL", action: "HOLD", return_after_5d: 12.34 },
        ],
        "/api/recommendation-cycles?recent_hits=true": [
          { id: "hit", ticker: "AAPL", status: "hit_stop", closed_at: new Date().toISOString() },
        ],
      };
      const body = { ...common, ...reports }[path];
      if (body === undefined) throw new Error("Unexpected API request: " + path);
      return { ok: true, json: async () => body };
    }),
  );
  return paths;
}

beforeEach(() => {
  localStorage.clear();
  localStorage.setItem("alphapilot_api_access_token", "test-token");
});
afterEach(() => vi.unstubAllGlobals());

it("loads one complete report for events and ticker freshness and reuses a fresh dashboard cache", async () => {
  const paths = serve({
    "/api/reports?report_type=domestic&limit=1": [summary("domestic")],
    "/api/reports?report_type=global&limit=1": [summary("global", [strategy])],
    "/api/reports/global": detail,
  });
  const first = render(<Dashboard />);
  expect(await screen.findByText("검증 실적 일정")).toBeVisible();
  fireEvent.click(first.container.querySelector("details.strategy-detail summary"));
  expect(screen.getByText(/제공자 saved-provider/)).toBeVisible();
  expect(screen.getAllByText(/12\.34%/).length).toBeGreaterThan(0);
  expect(screen.getByText(/AAPL 손절가 도달/)).toBeVisible();
  expect(paths).toContain("/api/performance-logs?report_id=global");
  expect(paths).not.toContain("/api/performance-logs");
  expect(paths).not.toContain("/api/recommendation-cycles");
  expect(paths.filter((path) => path.startsWith("/api/reports/"))).toEqual(["/api/reports/global"]);
  const count = paths.length;
  first.unmount();
  render(<Dashboard />);
  expect(screen.getByText("검증 실적 일정")).toBeVisible();
  expect(paths).toHaveLength(count);
});

it("shows an empty history without fetching a detail", async () => {
  const paths = serve({
    "/api/reports?report_type=domestic&limit=1": [],
    "/api/reports?report_type=global&limit=1": [],
  });
  render(<Dashboard />);
  await waitFor(() => expect(screen.queryByText(/포트폴리오 데이터를 불러오는 중/)).toBeNull());
  expect(screen.getByText("생성된 리포트가 없습니다.")).toBeVisible();
  expect(paths.some((path) => path.startsWith("/api/performance-logs"))).toBe(false);
  expect(paths.filter((path) => path.startsWith("/api/reports/"))).toEqual([]);
});
