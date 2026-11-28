import { expect, test, type Locator } from "@playwright/test";

async function labelPosition(field: Locator) {
  return field.evaluate(async (control) => {
    const caption = control.closest("label")!.querySelector(".floating-label")!;
    await Promise.all(caption.getAnimations().map((animation) => animation.finished));
    const labelBox = caption.getBoundingClientRect();
    const inputBox = control.getBoundingClientRect();
    if (labelBox.left < inputBox.left || labelBox.right > inputBox.right) return "outside";
    if (Math.abs(labelBox.top + labelBox.height / 2 - inputBox.top) <= 1) return "on border";
    if (labelBox.top >= inputBox.top && labelBox.bottom <= inputBox.bottom) return "inside";
    return "overlapping";
  });
}

test("the email label follows focus and value without moving the input", async ({ page }) => {
  await page.route("**/api/learner/v1/auth/session", (route) =>
    route.fulfill({ status: 401, json: {} }),
  );
  await page.goto("/");
  const email = page.getByRole("textbox", { name: "邮箱", exact: true });
  await expect(email).toBeVisible();
  const initialBox = await email.boundingBox();
  expect(await labelPosition(email)).toBe("inside");

  await email.focus();
  expect(await labelPosition(email)).toBe("on border");
  await email.fill("reader@example.com");
  await email.press("Tab");
  expect(await labelPosition(email)).toBe("on border");

  await page.emulateMedia({ reducedMotion: "reduce" });
  await email.fill("");
  expect(await labelPosition(email)).toBe("on border");
  await email.press("Tab");
  expect(await labelPosition(email)).toBe("inside");
  expect(await email.boundingBox()).toEqual(initialBox);
});
