import type { ImportedExercise } from "../../shared/api/contracts";

const MAX_EXERCISE_TEXT_LENGTH = 30_000;
const QUESTION_LABEL = /(?<!\S)(?:(?:Q(?:uestion)?[ \t]*)?([0-9]{1,4})(?:\.(?!\d)|[)、:])|\(([0-9]{1,4})\)|第[ \t]*([0-9]{1,4})[ \t]*题[ \t]*[:、.]?)/gi;
const OPTION_LABEL = /\[([A-Za-z])\]|\(([A-Za-z])\)|(?<!\S)([A-Z])[.)、:](?![A-Za-z]\.)/g;

const FORMAT_ERROR = "请给每道题加上数字题号，并用 A、B 等标记选项。";

interface QuestionStart {
  number: number;
  start: number;
  promptStart: number;
  optionIndex: number;
  startsNewLine: boolean;
}

function formatText(text: string): string {
  return text.trim().replace(/\s+/g, " ");
}

export function parseImportedExercises(source: string): {
  exercises: ImportedExercise[];
  error?: string;
} {
  const text = source.trim().replace(/\r\n?/g, "\n");
  if (!text) return { exercises: [] };
  if (source.length > MAX_EXERCISE_TEXT_LENGTH) {
    return { exercises: [], error: "习题最多可包含 30,000 个字符。" };
  }

  // Match full-width labels at the same offsets while preserving the copied text.
  const labels = text.replace(/[！-～]/g, (character) =>
    String.fromCharCode(character.charCodeAt(0) - 0xfee0),
  );
  const optionMarkers = [...labels.matchAll(OPTION_LABEL)].map((match) => ({
    label: (match[1] ?? match[2] ?? match[3] ?? "").toUpperCase(),
    start: match.index,
    end: match.index + match[0].length,
  }));
  const starts: QuestionStart[] = [];
  let optionIndex = 0;
  for (const match of labels.matchAll(QUESTION_LABEL)) {
    const start = match.index;
    while ((optionMarkers[optionIndex]?.start ?? Infinity) < start) optionIndex += 1;
    const previous = starts.at(-1);
    const startsAfterOptions = previous && optionIndex > previous.optionIndex;
    const startsNewLine = !labels.slice(labels.lastIndexOf("\n", start - 1) + 1, start).trim();
    const number = Number(match[1] ?? match[2] ?? match[3]);
    const question = { number, start, promptStart: start + match[0].length, optionIndex, startsNewLine };
    // A year at the end of the previous choice can look like an inline question number.
    const beforePrevious = starts.at(-2);
    const followsPreviousQuestion = beforePrevious && number === beforePrevious.number + 1;
    if (
      previous && !previous.startsNewLine && previous.optionIndex === optionIndex &&
      (startsNewLine || (followsPreviousQuestion && previous.number !== number))
    ) {
      starts[starts.length - 1] = question;
      continue;
    }
    // Inline numbers within a stem or an option can be part of the text.
    if (
      previous && !startsNewLine &&
      !(startsAfterOptions && optionMarkers[optionIndex]?.label === "A")
    ) {
      continue;
    }
    starts.push(question);
  }
  if (!starts.length) return { exercises: [], error: FORMAT_ERROR };

  const exercises: ImportedExercise[] = [];
  const numbers = new Set<number>();
  for (const [index, question] of starts.entries()) {
    const next = starts[index + 1];
    const markers = optionMarkers.slice(question.optionIndex, next?.optionIndex);
    const prompt = formatText(text.slice(question.promptStart, markers[0]?.start ?? next?.start));
    const options = markers.map((marker, option) => ({
      option_id: marker.label,
      text: formatText(text.slice(marker.end, markers[option + 1]?.start ?? next?.start)),
    }));
    if (
      !question.number || numbers.has(question.number) || !prompt || options.length < 2 ||
      options.some((option, position) => option.option_id.charCodeAt(0) !== 65 + position || !option.text)
    ) {
      return { exercises: [], error: `请检查第 ${question.number} 题的题干、选项和题号。选项请按 A、B 等顺序标记。` };
    }
    numbers.add(question.number);
    exercises.push({ number: question.number, prompt, options });
  }
  return { exercises };
}
