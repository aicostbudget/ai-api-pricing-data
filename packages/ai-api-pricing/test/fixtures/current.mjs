import { readFileSync } from "node:fs";

const load = path => JSON.parse(readFileSync(new URL(path, import.meta.url), "utf8"));
const current = load("../../../../api/v1/prices.json");
// Simulate a current feed with a real tier contract and a synthetic missing rate.
export const fixture = load("./prices.json");
fixture.generated_at = current.generated_at;
fixture.models = fixture.models.map(row => {
  if (row.model_id === "claude-haiku-5-5") return current.models.find(m => m.model_id === row.model_id);
  if (row.model_id === "aya-expanse-32b") return { ...row, model_id: "missing-cache-example" };
  return row;
});
