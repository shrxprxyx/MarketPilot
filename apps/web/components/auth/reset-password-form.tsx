"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useState } from "react";
import { useForm } from "react-hook-form";
import { z } from "zod";
import { AuthCard, Field, FormError } from "@/components/auth/auth-card";
import { Button } from "@/components/ui/button";
import { passwordReset } from "@/lib/api/client";
import { ApiError, GENERIC_DETAIL } from "@/lib/api/problem";

const schema = z.object({
  password: z.string().min(10, "Use at least 10 characters"),
});
type Values = z.infer<typeof schema>;

const signInLink = (
  <Link href="/login" className="text-foreground underline underline-offset-4">
    Go to sign in
  </Link>
);

export function ResetPasswordForm() {
  const token = useSearchParams().get("token");
  const [done, setDone] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const {
    register,
    handleSubmit,
    formState: { errors, isSubmitting },
  } = useForm<Values>({ resolver: zodResolver(schema) });

  async function submit({ password }: Values) {
    setError(null);
    try {
      await passwordReset("reset-password", { token, password });
      setDone(true);
    } catch (e) {
      setError(e instanceof ApiError ? e.detail : GENERIC_DETAIL);
    }
  }

  if (!token) {
    return (
      <AuthCard
        eyebrow="Password reset"
        title="This reset link is invalid"
        description="It may be incomplete, expired, or already used. Request a new one from the sign-in page."
        footer={signInLink}
      />
    );
  }

  if (done) {
    return (
      <AuthCard
        eyebrow="Password reset"
        title="Password changed"
        description="You have been signed out everywhere. Sign in with your new password."
        footer={signInLink}
      />
    );
  }

  return (
    <AuthCard
      eyebrow="Password reset"
      title="Choose a new password"
      description="Use at least 10 characters."
    >
      <form noValidate onSubmit={handleSubmit(submit)} className="flex flex-col gap-4">
        <Field
          id="password"
          label="New password"
          type="password"
          autoComplete="new-password"
          error={errors.password?.message}
          {...register("password")}
        />
        <FormError message={error} />
        <Button type="submit" size="lg" className="h-11 w-full" disabled={isSubmitting}>
          {isSubmitting ? "Saving…" : "Change password"}
        </Button>
      </form>
    </AuthCard>
  );
}
