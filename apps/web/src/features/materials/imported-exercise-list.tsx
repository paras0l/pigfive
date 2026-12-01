import type { ImportedExercise } from "../../shared/api/contracts";

export function ImportedExerciseList({ exercises }: { exercises: ImportedExercise[] }) {
  return (
    <ol className="imported-exercise-list">
      {exercises.map((exercise) => (
        <li key={exercise.number} value={exercise.number}>
          <p>{exercise.prompt}</p>
          <ol type="A">
            {exercise.options.map((option) => (
              <li key={option.option_id} value={option.option_id.charCodeAt(0) - 64}>
                {option.text}
              </li>
            ))}
          </ol>
        </li>
      ))}
    </ol>
  );
}
