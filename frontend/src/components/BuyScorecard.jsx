import { useState } from "react";
import { api } from "../api/client.js";
import { formatReturn, formatValue } from "../utils/formatters.js";

const reasons = {
  original: "최초 판단 또는 리포트 기록 없음",
  notification: "앱 알림 시각 미확인",
  market: "종목·시장 근거 불일치",
  range: "최초 매수 범위 미확인",
  basis: "당시 가격과 후속 가격의 기준 미확인",
  benchmark: "비교 ETF 자료 부족",
  split: "보유 기간 중 주식 분할·병합",
  prices: "가격 또는 거래량 부족",
  outside_range: "첫 시가가 매수 범위 밖",
  overlap: "동일 종목 보유 기간 중복",
  followup: "후속 거래일 자료 대기·부족",
};
const marketLabel = { KR: "국내", US: "미국" };
function points(n) {
  return n == null ? "—" : n.toFixed(2) + "%p";
}
function kst(value) {
  return new Date(value).toLocaleString("ko-KR", { timeZone: "Asia/Seoul" });
}

export default function BuyScorecard() {
  const [result, setResult] = useState(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  async function load() {
    setLoading(true);
    setError("");
    try {
      setResult(await api.recommendationStats.buyScorecard());
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  }
  return (
    <section className="panel">
      <div className="section-heading">
        <h2>알림 이후 BUY 성과</h2>
        <button type="button" disabled={loading} onClick={load}>
          {loading ? "조회 중…" : result ? "성과표 다시 조회" : "성과표 조회"}
        </button>
      </div>
      <p>
        최근 90일간 국내·미국 BUY 알림 이후 첫 정규장 시가가 당시 매수 범위 안에 있었던 경우를
        평가합니다. 장중에 도착한 알림은 다음 장부터 계산합니다.
      </p>
      {error && (
        <p className="alert" role="alert">
          {error}
        </p>
      )}
      {result && (
        <>
          <p className="field-hint">
            {kst(result.since)} ~ {kst(result.as_of)} (한국시간) · 연구용 추정 성과
          </p>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  {[
                    "시장 · 보유 기간",
                    "평가 / 전체",
                    "평균 비용 차감 수익률",
                    "순수익 양수 비율",
                    "비교 ETF",
                    "평균 초과수익",
                    "개별 최대 낙폭",
                  ].map((x) => (
                    <th key={x}>{x}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {result.groups.map((g) => (
                  <tr key={g.market + g.sessions}>
                    <td>
                      {marketLabel[g.market]} · {g.sessions}거래일
                    </td>
                    <td>
                      {g.evaluated} / {g.total}
                    </td>
                    <td>{formatReturn(g.net_pct)}</td>
                    <td>{formatReturn(g.positive_net_pct)}</td>
                    <td>
                      {g.benchmark} · {formatReturn(g.benchmark_pct)}
                    </td>
                    <td>{points(g.excess_pp)}</td>
                    <td>{formatReturn(g.worst_drawdown_pct)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <p className="field-hint">
            진입일을 포함한 5·20번째 거래일 종가로 평가합니다. 초과수익은 표본별 비용 차감
            수익률에서 같은 기간 비교 ETF의 가격 수익률을 뺀 평균입니다. 최대 낙폭은 개별 표본의
            시가·일별 종가 기준입니다. 배당과 장중 체결은 반영하지 않습니다.
          </p>
          {result.groups.map((g) => (
            <details key={g.market + g.sessions}>
              <summary>
                {marketLabel[g.market]} {g.sessions}거래일 · 평가 {g.evaluated}건 · 제외{" "}
                {g.total - g.evaluated}건
              </summary>
              <p>
                왕복 비용 {formatReturn(g.costs.total_cost_pct)} · 수수료{" "}
                {formatReturn(g.costs.fee_pct)} · 매도세 {formatReturn(g.costs.kr_tax_pct)} · 환전{" "}
                {formatReturn(g.costs.fx_spread_pct)} · 슬리피지{" "}
                {formatReturn(g.costs.slippage_pct)}
              </p>
              <ul>
                {Object.entries(g.excluded)
                  .sort((a, b) => b[1] - a[1])
                  .map(([reason, n]) => (
                    <li key={reason}>
                      {reasons[reason]} {n}건
                    </li>
                  ))}
              </ul>
              {g.trades.length > 0 && (
                <div className="table-wrap">
                  <table>
                    <thead>
                      <tr>
                        {[
                          "종목",
                          "최초 판단 (KST)",
                          "리포트 저장 (KST)",
                          "앱 알림 (KST)",
                          "진입일 · 시가",
                          "종료일 · 종가",
                          "순수익률",
                          "초과수익",
                        ].map((x) => (
                          <th key={x}>{x}</th>
                        ))}
                      </tr>
                    </thead>
                    <tbody>
                      {g.trades.map((t) => (
                        <tr key={t.cycle_id}>
                          <td>{t.ticker}</td>
                          <td>{kst(t.decision_at)}</td>
                          <td>{kst(t.saved_at)}</td>
                          <td>{kst(t.notified_at)}</td>
                          <td>
                            {t.entry_date} · {formatValue(t.entry_price)}
                          </td>
                          <td>
                            {t.exit_date} · {formatValue(t.exit_price)}
                          </td>
                          <td>{formatReturn(t.net_pct)}</td>
                          <td>{points(t.excess_pp)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </details>
          ))}
          <p className="field-hint">
            알림 시각은 앱에 기록된 시각입니다. 거래일은 KODEX 200(069500)·SPY 일봉을 기준으로
            추정하며 가격은 각각 원화·달러입니다. 관측 시작일부터 같은 종목의 보유 기간은 한 번만
            집계합니다. 비용에는 현재 설정과 유동성 미확인 시의 슬리피지 가정을 사용합니다.
          </p>
        </>
      )}
    </section>
  );
}
