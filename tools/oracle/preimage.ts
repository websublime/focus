// Loaded before upstream's tool by the differential (`bun --preload`): it
// writes down what upstream hashes into a Construction checkpoint's
// fingerprint, so the differential can say what Focus's fingerprint of the
// same evidence must be (SHAPES: checkpoint-fingerprint). Nothing upstream
// prints or writes changes.
import { appendFileSync } from "node:fs";

const log = process.env.ORACLE_PREIMAGE_LOG;
if (log) {
  const stringify = JSON.stringify;
  JSON.stringify = function (value: unknown, ...rest: unknown[]): string {
    const text = (stringify as (...args: unknown[]) => string).call(JSON, value, ...rest);
    if (rest.length === 0 && typeof text === "string") {
      const object = value as Record<string, unknown> | null;
      if (
        object !== null && typeof object === "object" && !Array.isArray(object) && object.version === 1 &&
        "record" in object && "claim" in object && "stages" in object && "unit_kind" in object
      ) {
        appendFileSync(log, stringify({ preimage: text }) + "\n");
      } else if (typeof value === "string" && value.includes("**Event**: WORKFLOW_STARTED")) {
        appendFileSync(log, stringify({ block: text }) + "\n");
      }
    }
    return text;
  } as typeof JSON.stringify;
}
