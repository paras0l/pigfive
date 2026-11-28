import type { CompletedSessionRecord } from "../../features/account/experience-storage";
import { difficultyLabel } from "../../features/progress/learning-experience-display";

const clock = new Intl.DateTimeFormat("zh-CN", {
  hour: "2-digit",
  minute: "2-digit",
  hourCycle: "h23",
});

interface HistoryDay {
  month: string;
  day: number | null;
  readings: { session: CompletedSessionRecord; time: string | null }[];
}

function groupByLocalDay(sessions: CompletedSessionRecord[]) {
  const groups = new Map<string, HistoryDay>();
  for (const session of sessions) {
    const date = new Date(session.completedAt);
    const valid = Number.isFinite(date.getTime());
    const month = valid ? `${date.getFullYear()}年${date.getMonth() + 1}月` : "";
    const day = valid ? date.getDate() : null;
    const label = day === null ? "日期待确认" : `${month}${day}日`;
    const reading = { session, time: valid ? clock.format(date) : null };
    const group = groups.get(label);
    if (group) group.readings.push(reading);
    else groups.set(label, { month, day, readings: [reading] });
  }
  return groups;
}

function answerSummary(session: CompletedSessionRecord) {
  if (session.completedTaskCount === 0) return "无完整作答";
  if (session.supportedTaskCount === 0) return `独立完成 ${session.completedTaskCount} 项`;
  return `完成 ${session.completedTaskCount} 项，其中 ${session.supportedTaskCount} 项用过提示`;
}

export function ReadingHistoryList({ sessions }: { sessions: CompletedSessionRecord[] }) {
  return (
    <div className="history-list">
      {Array.from(groupByLocalDay(sessions), ([label, { month, day, readings }]) => (
        <div className="history-day" key={label}>
          <h3 className="history-date" aria-label={label}>
            {day === null ? label : (
              <>
                <span className="history-month">{month}</span>
                <span className="history-day-number">{day}<small>日</small></span>
              </>
            )}
          </h3>
          <ol className="history-sessions" aria-label={label} role="list">
            {readings.map(({ session, time }) => {
              const difficulty = difficultyLabel(session.difficultyRating);
              return (
                <li key={session.workflowRunId}>
                  <div>
                    <h4 className="history-title">
                      {session.materialTitle || (time ? <time dateTime={session.completedAt}>{time}</time> : "阅读记录")}
                    </h4>
                    <p className="history-details">
                      {answerSummary(session)}
                      {difficulty && <> · <span>难度{difficulty}</span></>}
                    </p>
                  </div>
                  {time && session.materialTitle && <time className="history-time" dateTime={session.completedAt}>{time}</time>}
                </li>
              );
            })}
          </ol>
        </div>
      ))}
    </div>
  );
}
