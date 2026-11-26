import { readFileSync, readdirSync } from "node:fs";
import { dirname, join, relative } from "node:path";
import { fileURLToPath } from "node:url";

const appRoot = dirname(dirname(fileURLToPath(import.meta.url)));
const colorPattern = /#[\da-f]{3,8}\b|(?:rgb|hsl)a?\([^)]*\)/gi;
const legacyBudgets = new Map([
  [
    [
      "src/shared/ui/foundation.css",
      "src/features/reading/workspace-material.css",
      "src/features/reading/workspace-task.css",
      "src/features/progress/progress.css",
      "src/shared/ui/learner-surfaces.css",
      "src/shared/ui/desktop-surfaces.css",
      "src/features/reading/reading-layout.css",
      "src/features/materials/training-queue.css",
      "src/features/reading/annotation-layout.css",
    ],
    918,
  ],
  [["src/shared/ui/motion.css"], 20],
]);

const errors = [];

for (const [paths, budget] of legacyBudgets) {
  const source = paths.map((path) => readFileSync(join(appRoot, path), "utf8")).join("\n");
  const count = source.match(colorPattern)?.length ?? 0;
  if (count > budget) {
    errors.push(`${paths.join(", ")}: hard-coded color budget increased (${count} > ${budget})`);
  }
}

function walk(directory) {
  return readdirSync(directory, { withFileTypes: true }).flatMap((entry) => {
    const path = join(directory, entry.name);
    return entry.isDirectory() ? walk(path) : [path];
  });
}

for (const path of [
  ...walk(join(appRoot, "app")),
  ...walk(join(appRoot, "src/features")),
  ...walk(join(appRoot, "src/shared/shell")),
]) {
  if (!path.endsWith(".tsx")) continue;
  const source = readFileSync(path, "utf8");
  if (colorPattern.test(source)) {
    errors.push(`${relative(appRoot, path)}: move visual color literals into theme tokens`);
  }
  colorPattern.lastIndex = 0;
  if (!path.endsWith("layout.tsx") && /theme\s*===\s*["']/.test(source)) {
    errors.push(`${relative(appRoot, path)}: business components must not branch on a theme id`);
  }
}

const anchors = readFileSync(join(appRoot, "src/shared/theme/anchors.css"), "utf8");
if (/:root:not\(\[data-theme=["']ragdoll["']\]\)\s+\[data-theme-slot\]/.test(anchors)) {
  errors.push(
    "theme/anchors.css: theme slots must use manifest capabilities, not a concrete theme id",
  );
}

if (errors.length > 0) {
  console.error(errors.join("\n"));
  process.exit(1);
}

console.log("Theme contract check passed.");
