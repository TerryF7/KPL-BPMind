import type { PairReview } from "./pairReview";

const roles = { lineup: "阵容分析", opponent: "对手分析" };

export function PairReviewView({ result }: { result: PairReview }) {
  if (!result.options.length) return null;
  const facts = result.options.flatMap(option => option.facts);
  return <div className="pair-review">
    {!!result.reviews.length && <div className="pair-opinions">
      {result.reviews.map(review => {
        const option = result.options.find(item => item.id === review.optionId)!;
        return <section key={review.role} aria-label={roles[review.role]}>
          <p><strong>{roles[review.role]}</strong>　{option.title}</p>
          <p className="pair-basis">事实依据 · {option.facts.filter(f => review.refs.includes(f.id)).map(f => f.text).join(" ")}</p>
          <p>战术推断 · {review.judgment}</p>
          <p>潜在风险 · {review.risk}</p>
          <p>应对建议 · {review.response}</p>
        </section>;
      })}
    </div>}
    {result.options.map(option => <details className="ai-evidence" key={option.id}>
      <summary>{option.title} · 查看依据</summary>
      {option.facts.map(fact => <p key={fact.id}>{facts.indexOf(fact) + 1}. {roles[fact.role]} · {fact.text}</p>)}
    </details>)}
    <p className="pair-source">{result.source}</p>
  </div>;
}
