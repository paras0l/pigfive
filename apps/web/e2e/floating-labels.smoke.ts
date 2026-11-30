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

test("the reading material search keeps the field width when the submit button appears", async ({ page }) => {
  await page.route("**/api/learner/v1/auth/session", (route) => route.fulfill({ json: {
    learner_id: "floating_label_test",
    nickname: "测试游客",
    email: "",
    invite_code: "",
    invited_count: 0,
    account_type: "guest",
  } }));
  await page.route("**/api/learner/v1/training-materials/page?*", (route) => route.fulfill({ json: {
    items: [], page: 1, page_size: 12, total_items: 0, total_pages: 1,
  } }));
  await page.goto("/");
  const form = page.getByRole("search", { name: "阅读材料" });
  const search = form.getByRole("searchbox", { name: "搜索阅读材料" });
  const submit = form.getByRole("button", { name: "搜索", exact: true });
  await expect(search).toBeVisible();
  await expect(page.getByText("共 0 篇材料", { exact: true })).toBeVisible();
  await expect(submit).toHaveCount(0);
  await search.scrollIntoViewIfNeeded();
  expect(await labelPosition(search)).toBe("inside");
  const [initialBox, formBox] = await Promise.all([search.boundingBox(), form.boundingBox()]);
  if (!initialBox || !formBox) throw new Error("Missing empty search field");
  expect(initialBox.width).toBeCloseTo(formBox.width, 0);

  await search.focus();
  expect(await labelPosition(search)).toBe("on border");
  await expect(search).toHaveCSS("outline-style", "none");
  await expect(search).toHaveCSS("border-inline-start-width", "2px");
  expect(await search.boundingBox()).toEqual(initialBox);

  await search.fill("   ");
  await expect(submit).toHaveCount(0);
  await search.fill("rain garden");
  await expect(submit).toBeVisible();
  await expect(form.getByRole("button")).toHaveCount(1);
  await search.press("Enter");
  await expect(page.getByText("没有符合搜索条件的材料", { exact: true })).toBeVisible();
  const [filledInput, submitBox, rowBox] = await Promise.all(
    [search, submit, page.locator(".training-queue-browser")].map((element) => element.boundingBox()),
  );
  if (!filledInput || !submitBox || !rowBox) throw new Error("Missing search controls");
  expect(filledInput.x).toBeLessThan(initialBox.x);
  expect(filledInput.width).toBeCloseTo(initialBox.width, 0);
  expect(submitBox.x + submitBox.width).toBeCloseTo(rowBox.x + rowBox.width, 0);
  expect(submitBox.y).toBeCloseTo(filledInput.y, 0);
  expect(submitBox.height).toBe(filledInput.height);
  expect(submitBox.width).toBeGreaterThanOrEqual(96);

  await search.press("Tab");
  await expect(submit).toBeFocused();
  expect(await labelPosition(search)).toBe("on border");
  await page.setViewportSize({ width: 320, height: 740 });
  const [narrowInput, narrowSubmit] = await Promise.all([search.boundingBox(), submit.boundingBox()]);
  if (!narrowInput || !narrowSubmit) throw new Error("Missing narrow search controls");
  expect(narrowSubmit.y).toBeGreaterThanOrEqual(narrowInput.y + narrowInput.height);
  expect(narrowSubmit.height).toBe(narrowInput.height);
  expect(narrowSubmit.x + narrowSubmit.width).toBeCloseTo(narrowInput.x + narrowInput.width, 0);

  await search.fill("");
  await expect(search).toHaveValue("");
  await expect(submit).toHaveCount(0);
  await expect(page.getByText("队列里还没有个性化材料", { exact: true })).toBeVisible();
  expect((await search.boundingBox())?.width).toBeCloseTo(narrowInput.width, 0);
  await search.press("Tab");
  expect(await labelPosition(search)).toBe("inside");
});
