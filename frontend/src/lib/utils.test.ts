import { describe, expect, it } from "vitest";

import { safeNext } from "@/components/auth/form-bits";

import { fmtMoney, fmtPercent, hostname, humanize, initials } from "./format";
import { passwordProblem } from "./password";

describe("passwordProblem mirrors the backend policy", () => {
  it.each([
    ["short1A", "Use at least 10 characters."],
    ["alllowercase1", "Include upper- and lower-case letters and a digit."],
    ["ALLUPPERCASE1", "Include upper- and lower-case letters and a digit."],
    ["NoDigitsHere", "Include upper- and lower-case letters and a digit."],
    ["Correct-Horse-42", null],
  ])("%s", (pw, expected) => expect(passwordProblem(pw)).toBe(expected));
});

describe("safeNext prevents open redirects", () => {
  it.each([
    ["/app/contacts?x=1", "/app/contacts?x=1"],
    ["/accept-invite?token=abc", "/accept-invite?token=abc"],
    ["https://evil.example/app", "/app"],
    ["//evil.example", "/app"],
    ["/settings", "/app"],
    [null, "/app"],
  ])("%s -> %s", (next, expected) => expect(safeNext(next)).toBe(expected));
});

describe("formatting", () => {
  it("formats rates, money and labels", () => {
    expect(fmtPercent(0.1234)).toBe("12.3%");
    expect(fmtPercent(null)).toBe("—");
    expect(fmtMoney(1250000, "USD")).toContain("12,500");
    expect(humanize("meeting_requested")).toBe("Meeting requested");
    expect(initials("Ada Lovelace King")).toBe("AL");
    expect(hostname("https://www.example.com/path")).toBe("example.com");
  });
});
