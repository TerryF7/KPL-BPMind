import { ChevronLeft, ChevronRight } from "lucide-react";

type Props = {
  label: string;
  page: number;
  pages: number;
  pageAnim?: string;
  onChange: (page: number) => void;
};

export function Pagination({ label, page, pages, pageAnim, onChange }: Props) {
  if (pages <= 1) return null;
  return <div className="pagination" role="group" aria-label={label + "分页"}>
    <button type="button" aria-label={label + "上一页"} disabled={!page} onClick={() => onChange(page - 1)}>
      <ChevronLeft size={15} aria-hidden="true"/>
    </button>
    <select className="branded-select pagination-current" data-page-anim={pageAnim} aria-label={label + "页码"}
      title="选择页码" value={page} onChange={e => onChange(Number(e.target.value))}>
      {Array.from({ length: pages }, (_, i) =>
        <option key={i} value={i} aria-label={`第 ${i + 1} 页，共 ${pages} 页`}>{i + 1} / {pages}</option>)}
    </select>
    <span className="visually-hidden" aria-live="polite">{label}第 {page + 1} 页，共 {pages} 页</span>
    <button type="button" aria-label={label + "下一页"} disabled={page + 1 === pages} onClick={() => onChange(page + 1)}>
      <ChevronRight size={15} aria-hidden="true"/>
    </button>
  </div>;
}
