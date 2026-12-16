import { reviewBasis, type PairReview } from "./pairReview";
import type { ChatTrace } from "./chatStream";

const roles = { lineup: "阵容分析", opponent: "对手分析" };

export function PairReviewView({ result, trace }: { result: PairReview; trace?: ChatTrace }) {
  if (!result.options.length) return null;
  const facts = result.options.flatMap(option => option.facts);
  const difference = result.status === "disagree" && result.reviews.find(r => r.role === "opponent")?.comparison;
  const contests = result.options.map(o => o.facts.find(f => f.id === o.id + "_contest")?.text);
  // 模型可能把相同的争抢记录解读成差异。直接展示原文，保留“未知”和“无”的区别。
  const commonContest = contests.length > 1 && contests.every(t => t === contests[0]) && contests[0];
  return <div className="pair-review">
    {!!result.reviews.length && <div className="pair-opinions">
      {result.reviews.map(review => {
        const option = result.options.find(item => item.id === review.optionId)!;
        const background = option.facts.find(f => f.id === review.backgroundRef);
        const { facts, extra } = reviewBasis(option, [review]);
        return <section key={review.role} aria-label={roles[review.role]}>
          <p><strong>{roles[review.role]}</strong>　{option.title}</p>
          <p>战术推断 · {review.judgment}</p>
          <p className="pair-basis">事实依据 · {facts}</p>
          {extra && <p className="pair-basis">程序补充 · {extra}</p>}
          {!difference && review.comparison && <p className="pair-basis">程序对比 · {review.comparison}</p>}
          <p>潜在风险 · {review.risk}</p>
          <p>应对建议 · {review.response}</p>
          {background && <p className="pair-basis">历史背景 · {background.text}对阵组合与本次预判不同，仅供参考。</p>}
        </section>;
      })}
    </div>}
    {!result.reviews.length && <p><strong>{result.options[0].title}</strong>　{reviewBasis(result.options[0], []).facts}</p>}
    {difference && <p className="pair-difference"><strong>分歧核对</strong>　{difference}</p>}
    {!difference && commonContest && <p className="ai-notice">程序核对 · 各方案均显示「{commonContest}」</p>}
    {trace?.steps.filter(s => s.reason && (s.step === roles.lineup || s.step === roles.opponent)).map(s =>
      <p className="ai-notice" key={s.step}>{s.step} · {s.reason}</p>)}
    {result.options.length > 1 && <details className="ai-evidence">
      <summary>对比争抢点与对手可选空间</summary>
      {result.options.map(option => <p key={option.id}>
        <strong>{option.title}</strong><br/>
        {option.facts.filter(f => f.id === option.id + "_contest" || f.id === option.id + "_last")
          .map(f => f.text).join(" ")}
      </p>)}
    </details>}
    {result.options.map(option => <details className="ai-evidence" key={option.id}>
      <summary>{option.title} · 查看依据</summary>
      {option.facts.map(fact => <p key={fact.id}>{facts.indexOf(fact) + 1}. {roles[fact.role]} · {fact.text}</p>)}
    </details>)}
    <p className="pair-source">{result.source}</p>
  </div>;
}
