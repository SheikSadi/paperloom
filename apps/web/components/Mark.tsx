export function Mark({ className = "h-8 w-8" }: { className?: string }) {
  return (
    <svg viewBox="0 0 32 32" className={className} aria-hidden="true">
      <rect width="32" height="32" rx="8" fill="#1d5c4d" />
      <path
        d="M8 10h16M8 16h16M8 22h9"
        stroke="#f6f1e7"
        strokeWidth="1.7"
        strokeLinecap="round"
      />
      <circle cx="23.2" cy="22" r="2.1" fill="#e7b6a6" />
    </svg>
  );
}
