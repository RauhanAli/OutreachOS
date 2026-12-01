/** Mirrors backend validate_password_strength so users get the error before submitting. */
export const PASSWORD_HINT = "At least 10 characters, with an upper-case letter, a lower-case letter and a digit.";

export function passwordProblem(pw: string): string | null {
  if (pw.length < 10) return "Use at least 10 characters.";
  if (pw.toLowerCase() === pw || pw.toUpperCase() === pw || !/\d/.test(pw)) return "Include upper- and lower-case letters and a digit.";
  return null;
}
