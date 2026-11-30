import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { ForgotPasswordForm } from "@/components/auth/forgot-password-form";
import { ResetPasswordForm } from "@/components/auth/reset-password-form";

let search = "";
vi.mock("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams(search),
}));

const passwordReset = vi.fn();
vi.mock("@/lib/api/client", () => ({
  passwordReset: (...a: unknown[]) => passwordReset(...a),
}));

beforeEach(() => {
  passwordReset.mockReset();
  search = "";
});

describe("ForgotPasswordForm", () => {
  it("asks for the email and then tells the user to check their inbox", async () => {
    passwordReset.mockResolvedValue(undefined);
    const user = userEvent.setup();
    render(<ForgotPasswordForm />);
    await user.type(screen.getByLabelText("Email"), "ann@example.com");
    await user.click(screen.getByRole("button", { name: /send reset link/i }));
    expect(await screen.findByText("Check your email")).toBeInTheDocument();
    expect(passwordReset).toHaveBeenCalledWith("forgot-password", { email: "ann@example.com" });
  });

  it("rejects an invalid email without calling the API", async () => {
    const user = userEvent.setup();
    render(<ForgotPasswordForm />);
    await user.type(screen.getByLabelText("Email"), "nope");
    await user.click(screen.getByRole("button", { name: /send reset link/i }));
    expect(await screen.findByText("Enter a valid email")).toBeInTheDocument();
    expect(passwordReset).not.toHaveBeenCalled();
  });
});

describe("ResetPasswordForm", () => {
  it("shows an invalid-link state when the token is missing", () => {
    render(<ResetPasswordForm />);
    expect(screen.getByText("This reset link is invalid")).toBeInTheDocument();
    expect(passwordReset).not.toHaveBeenCalled();
  });

  it("sends the token and new password", async () => {
    passwordReset.mockResolvedValue(undefined);
    search = "token=abc123";
    const user = userEvent.setup();
    render(<ResetPasswordForm />);
    await user.type(screen.getByLabelText("New password"), "correct-horse-1");
    await user.click(screen.getByRole("button", { name: /change password/i }));
    expect(await screen.findByText("Password changed")).toBeInTheDocument();
    expect(passwordReset).toHaveBeenCalledWith("reset-password", {
      token: "abc123",
      password: "correct-horse-1",
    });
  });

  it("blocks a password under 10 characters", async () => {
    search = "token=abc123";
    const user = userEvent.setup();
    render(<ResetPasswordForm />);
    await user.type(screen.getByLabelText("New password"), "short");
    await user.click(screen.getByRole("button", { name: /change password/i }));
    expect(await screen.findByText("Use at least 10 characters")).toBeInTheDocument();
    expect(passwordReset).not.toHaveBeenCalled();
  });
});
