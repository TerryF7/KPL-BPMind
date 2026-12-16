export function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

export function isText(value: unknown): value is string {
  return typeof value === "string" && !!value.trim();
}

export function sameIds(value: unknown, expected: string[]) {
  return Array.isArray(value) && value.length === expected.length && expected.every((id, i) => value[i] === id);
}
