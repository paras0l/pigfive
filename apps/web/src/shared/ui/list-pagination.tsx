import "./list-pagination.css";

interface ListPaginationProps {
  label: string;
  page: number;
  totalPages: number;
  onChange: (page: number) => void;
}

export function ListPagination({ label, page, totalPages, onChange }: ListPaginationProps) {
  if (totalPages <= 1) return null;

  return (
    <nav className="list-pagination" aria-label={label}>
      <button type="button" className="quiet-button" disabled={page <= 1} onClick={() => onChange(page - 1)}>
        上一页
      </button>
      <span role="status">第 {page} / {totalPages} 页</span>
      <button type="button" className="quiet-button" disabled={page >= totalPages} onClick={() => onChange(page + 1)}>
        下一页
      </button>
    </nav>
  );
}
