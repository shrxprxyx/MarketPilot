"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import Link from "next/link";
import { useState } from "react";
import { useForm } from "react-hook-form";
import { z } from "zod";
import { AuthCard, Field, FormError } from "@/components/auth/auth-card";
import { Button } from "@/components/ui/button";
import { passwordReset } from "@/lib/api/client";
import { ApiError, GENERIC_DETAIL } from "@/lib/api/problem";

const schema = z.object({ email: z.string().email("Enter a valid email") });
type Values = z.infer<typeof schema>;

const signInLink = (
  <Link href="/login" className="text-foreground underline underline-offset-4">
    Back to sign in
  </Link>
);

export function ForgotPasswordForm() {
  const [sent, setSent] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const {
    register,
    handleSubmit,
    formState: { errors, isSubmitting },
  } = useForm<Values>({ resolver: zodResolver(schema) });

  async function submit(body: Values) {
    setError(null);
    try {
      await passwordReset("forgot-password", body);
      setSent(true);
    } catch (e) {
      setError(e instanceof ApiError ? e.detail : GENERIC_DETAIL);
    }
  }

  if (sent) {
    return (
      <AuthCard
        eyebrow="Password reset"
        title="Check your email"
        description="If an account exists for that address, we have sent a link to choose a new password. It expires in 1 hour."
        footer={signInLink}
      />
    );
  }

  return (
    <AuthCard
      eyebrow="Password reset"
      title="Forgot your password?"
      description="Enter your email and we will send you a link to choose a new one."
      footer={signInLink}
    >
      <form noValidate onSubmit={handleSubmit(submit)} className="flex flex-col gap-4">
        <Field
          id="email"
          label="Email"
          type="email"
          autoComplete="email"
          error={errors.email?.message}
          {...register("email")}
        />
        <FormError message={error} />
        <Button type="submit" size="lg" className="h-11 w-full" disabled={isSubmitting}>
          {isSubmitting ? "Sending…" : "Send reset link"}
        </Button>
      </form>
    </AuthCard>
  );
}
