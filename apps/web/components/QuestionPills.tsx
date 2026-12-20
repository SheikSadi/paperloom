"use client";

export function QuestionPills({
  questions,
  disabled,
  label,
  onPick,
}: {
  questions: string[];
  disabled?: boolean;
  label: string;
  onPick: (question: string) => void;
}) {
  if (!questions.length) return null;
  return (
    <div className="question-pills" role="group" aria-label={label}>
      {questions.map((question) => (
        <button
          key={question}
          type="button"
          className="question-pill"
          disabled={disabled}
          onClick={() => onPick(question)}
        >
          {question}
        </button>
      ))}
    </div>
  );
}
