import { createHmac } from "node:crypto";
import { expect, test, type Page } from "@playwright/test";

/**
 * Two-factor sign-in end to end: a recruiter turns it on from their account,
 * signs in with a code from the app and then with a recovery code, and an
 * administrator resets it after the recruiter "loses their phone". The reset
 * leaves the seeded recruiter signing in with a password again, as other
 * scenarios expect.
 */

const RECRUITER = "recruiter@example.test";

function base32(secret: string): Buffer {
  const alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";
  let bits = "";
  for (const char of secret.replace(/[\s=]/g, "").toUpperCase()) {
    bits += alphabet.indexOf(char).toString(2).padStart(5, "0");
  }
  const bytes = bits.match(/.{8}/g) ?? [];
  return Buffer.from(bytes.map(byte => parseInt(byte, 2)));
}

/** RFC 6238, as an authenticator app computes it, `ahead` steps from now. */
function totp(secret: string, ahead = 0): string {
  const step = Math.floor(Date.now() / 30_000) + ahead;
  const counter = Buffer.alloc(8);
  counter.writeBigUInt64BE(BigInt(step));
  const digest = createHmac("sha1", base32(secret)).update(counter).digest();
  const offset = digest[digest.length - 1] & 0x0f;
  return String((digest.readUInt32BE(offset) & 0x7fffffff) % 1_000_000).padStart(6, "0");
}

async function enterPassword(page: Page, email: string) {
  await page.goto("/");
  await page.getByLabel("Work email").fill(email);
  await page.getByRole("button", { name: "Continue" }).click();
  await page.getByLabel("Password").fill("development-password");
  await page.getByRole("button", { name: "Sign in" }).click();
}

async function expectSignedIn(page: Page) {
  await expect(page.getByRole("heading", { name: /^Hiring overview/ })).toBeVisible();
}

async function signOut(page: Page) {
  await page.getByRole("button", { name: "Sign out" }).click();
  await expect(page.getByLabel("Work email")).toBeVisible();
}

test("a recruiter protects their account with two-factor sign-in, and an administrator resets it", async ({ page }) => {
  await enterPassword(page, RECRUITER);
  await expectSignedIn(page);
  await page.goto("/account");

  const section = page.getByRole("region", { name: "Two-factor sign-in" });
  await section.getByRole("button", { name: "Set up two-factor sign-in" }).click();
  await section.getByLabel("Confirm your password").fill("development-password");
  await section.getByRole("button", { name: "Continue" }).click();
  await expect(section.getByRole("img", { name: "QR code to add openATS to your authenticator app" })).toBeVisible();
  const secret = (await section.locator(".two-factor-key").textContent())!.replace(/\s/g, "");
  await section.getByLabel("Code from the app").fill(totp(secret));
  await section.getByRole("button", { name: "Turn on" }).click();

  const codes = section.getByRole("list", { name: "Recovery codes" }).getByRole("listitem");
  await expect(codes).toHaveCount(10);
  const recoveryCode = (await codes.first().textContent())!.trim();
  await section.getByLabel("I have saved these codes somewhere safe").check();
  await section.getByRole("button", { name: "Done" }).click();
  await expect(section.getByText("10 of 10 recovery codes left.")).toBeVisible();
  await signOut(page);

  // The password alone no longer signs in. The code from setup is spent, so
  // use the next one, which the server accepts within its clock allowance.
  await enterPassword(page, RECRUITER);
  await expect(page.getByRole("heading", { name: "Two-factor sign-in" })).toBeVisible();
  await page.getByLabel("Authentication code").fill("000000");
  await page.getByRole("button", { name: "Verify" }).click();
  await expect(page.getByRole("alert")).toHaveText("That code is not valid.");
  await page.getByLabel("Authentication code").fill(totp(secret, 1));
  await page.getByRole("button", { name: "Verify" }).click();
  await expectSignedIn(page);
  await signOut(page);

  await enterPassword(page, RECRUITER);
  await page.getByRole("button", { name: "Lost your device? Use a recovery code" }).click();
  await page.getByLabel("Recovery code").fill(recoveryCode);
  await page.getByRole("button", { name: "Verify" }).click();
  await expectSignedIn(page);
  await page.goto("/account");
  await expect(section.getByText("9 of 10 recovery codes left.")).toBeVisible();
  await signOut(page);

  await enterPassword(page, "dev@example.test");
  await expectSignedIn(page);
  await page.goto("/settings/team");
  const riley = page.getByRole("table", { name: "Team members" }).getByRole("row").filter({ hasText: "Riley Recruiter" });
  await expect(riley.getByRole("cell", { name: "On", exact: true })).toBeVisible();
  await riley.getByRole("button", { name: "Change access for Riley Recruiter" }).click();
  await page.getByRole("button", { name: "Reset two-factor sign-in" }).click();
  await page.getByRole("button", { name: "Confirm reset" }).click();
  await expect(riley.getByRole("cell", { name: "Off", exact: true })).toBeVisible();
  await signOut(page);

  await enterPassword(page, RECRUITER);
  await expectSignedIn(page);
});

test("an organization requires two-factor sign-in, and a member sets one up mid-sign-in", async ({ page }) => {
  // The administrator turns their own on first: the rule cannot be made by
  // someone who has not met it.
  await enterPassword(page, "dev@example.test");
  await expectSignedIn(page);
  await page.goto("/settings/two-factor");
  const rule = page.getByRole("region", { name: "Two-factor sign-in for everyone" });
  await rule.getByRole("button", { name: "Require two-factor sign-in" }).click();
  await rule.getByRole("button", { name: "Require it" }).click();
  await expect(rule.getByRole("alert")).toContainText("your own two-factor sign-in");

  await page.goto("/account");
  const own = page.getByRole("region", { name: "Two-factor sign-in" });
  await own.getByRole("button", { name: "Set up two-factor sign-in" }).click();
  await own.getByLabel("Confirm your password").fill("development-password");
  await own.getByRole("button", { name: "Continue" }).click();
  const ownSecret = (await own.locator(".two-factor-key").textContent())!.replace(/\s/g, "");
  await own.getByLabel("Code from the app").fill(totp(ownSecret));
  await own.getByRole("button", { name: "Turn on" }).click();
  // Kept for the clean-up: a recovery code works whatever the clock is doing,
  // where a second authenticator code within the same minute would not.
  const ownRecovery = (await own.getByRole("list", { name: "Recovery codes" })
    .getByRole("listitem").first().textContent())!.trim();
  await own.getByLabel("I have saved these codes somewhere safe").check();
  await own.getByRole("button", { name: "Done" }).click();

  await page.goto("/settings/two-factor");
  await rule.getByRole("button", { name: "Require two-factor sign-in" }).click();
  await rule.getByRole("button", { name: "Require it" }).click();
  await expect(rule.getByRole("status")).toContainText("now required");
  await signOut(page);

  // A member with a password and no app is not refused: they set one up, and
  // only then is there a session.
  await enterPassword(page, RECRUITER);
  await expect(page.getByRole("heading", { name: "Two-factor sign-in" })).toBeVisible();
  await expect(page.getByText(/Your organization requires two-factor sign-in/)).toBeVisible();
  const secret = (await page.locator(".two-factor-key").textContent())!.replace(/\s/g, "");
  await page.getByLabel("Code from the app").fill("000000");
  await page.getByRole("button", { name: "Turn on and sign in" }).click();
  await expect(page.getByRole("alert")).toBeVisible();
  await page.getByLabel("Code from the app").fill(totp(secret));
  await page.getByRole("button", { name: "Turn on and sign in" }).click();
  await expect(page.locator(".recovery-codes li").first()).toBeVisible();
  await page.getByLabel("I have saved these codes somewhere safe").check();
  await page.getByRole("button", { name: "Continue to openATS" }).click();
  await expectSignedIn(page);

  // From then on it is an ordinary second factor.
  await page.goto("/account");
  await expect(own.getByText("10 of 10 recovery codes left.")).toBeVisible();
  await own.getByRole("button", { name: "Turn off" }).click();
  await own.getByLabel("Password").fill("development-password");
  await own.getByLabel("Code from your app, or a recovery code").fill(totp(secret, 1));
  await own.getByRole("button", { name: "Turn off two-factor sign-in" }).click();
  // Named after whichever organization required it, which the seed decides.
  await expect(own.getByRole("alert")).toContainText("Two-factor sign-in is required by");

  // Put the workspace back as the other scenarios expect to find it: the rule
  // lifted, the administrator's own second factor off, and the recruiter's reset.
  await signOut(page);
  await enterPassword(page, "dev@example.test");
  await page.getByLabel("Authentication code").fill(totp(ownSecret, 1));
  await page.getByRole("button", { name: "Verify" }).click();
  await expectSignedIn(page);
  await page.goto("/settings/two-factor");
  await rule.getByRole("button", { name: "Stop requiring it" }).click();
  await expect(rule.getByRole("status")).toContainText("no longer required");

  await page.goto("/settings/team");
  const riley = page.getByRole("table", { name: "Team members" }).getByRole("row").filter({ hasText: "Riley Recruiter" });
  await expect(riley.getByRole("cell", { name: "On", exact: true })).toBeVisible();
  await riley.getByRole("button", { name: "Change access for Riley Recruiter" }).click();
  await page.getByRole("button", { name: "Reset two-factor sign-in" }).click();
  await page.getByRole("button", { name: "Confirm reset" }).click();
  await expect(riley.getByRole("cell", { name: "Off", exact: true })).toBeVisible();

  await page.goto("/account");
  await own.getByRole("button", { name: "Turn off" }).click();
  await own.getByLabel("Password").fill("development-password");
  await own.getByLabel("Code from your app, or a recovery code").fill(ownRecovery);
  await own.getByRole("button", { name: "Turn off two-factor sign-in" }).click();
  await expect(own.getByRole("button", { name: "Set up two-factor sign-in" })).toBeVisible();
});
