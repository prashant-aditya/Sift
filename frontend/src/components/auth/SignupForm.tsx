"use client";

import { useState } from "react";
import Link from "next/link";
import { useForm, useWatch } from "react-hook-form";
import { z } from "zod";
import { zodResolver } from "@hookform/resolvers/zod";
import { AlertCircle, Check, Github, Loader2, Lock, Mail, MailCheck, X } from "lucide-react";
import { useAuth } from "@/hooks/useAuth";
import {
  AuthCard,
  AuthDivider,
  AuthField,
  authLinkClass,
  authPrimaryClass,
  authSecondaryClass,
} from "@/components/auth/AuthLayout";
import { cn } from "@/lib/utils";

const signupSchema = z
  .object({
    email: z.string().email("Please enter a valid email address"),
    password: z.string().min(8, "Password must be at least 8 characters"),
    confirmPassword: z.string(),
  })
  .refine((data) => data.password === data.confirmPassword, {
    message: "Passwords do not match",
    path: ["confirmPassword"],
  });

type SignupValues = z.infer<typeof signupSchema>;

interface PasswordCheck {
  label: string;
  test: (pw: string) => boolean;
}

const PASSWORD_CHECKS: PasswordCheck[] = [
  { label: "At least 8 characters", test: (pw) => pw.length >= 8 },
  { label: "Contains uppercase letter", test: (pw) => /[A-Z]/.test(pw) },
  { label: "Contains lowercase letter", test: (pw) => /[a-z]/.test(pw) },
  { label: "Contains a number", test: (pw) => /\d/.test(pw) },
];

function getStrength(password: string): number {
  return PASSWORD_CHECKS.filter((c) => c.test(password)).length;
}

const STRENGTH_LABELS = ["Weak", "Fair", "Good", "Strong"] as const;
const STRENGTH_COLORS = ["bg-destructive", "bg-warning", "bg-warning", "bg-success"] as const;

export function SignupForm() {
  const { signUp, signInWithGitHub } = useAuth();
  const [serverError, setServerError] = useState<string | null>(null);
  const [success, setSuccess] = useState(false);
  const [isGitHubLoading, setIsGitHubLoading] = useState(false);

  const {
    register,
    handleSubmit,
    formState: { errors, isSubmitting },
    control,
  } = useForm<SignupValues>({
    resolver: zodResolver(signupSchema),
    defaultValues: { email: "", password: "", confirmPassword: "" },
  });

  const password = useWatch({ control, name: "password", defaultValue: "" });
  const strength = getStrength(password);

  async function onSubmit(data: SignupValues) {
    setServerError(null);
    const { error } = await signUp(data.email, data.password);
    if (error) {
      setServerError(error.message);
    } else {
      setSuccess(true);
    }
  }

  async function handleGitHub() {
    setServerError(null);
    setIsGitHubLoading(true);
    const { error } = await signInWithGitHub();
    if (error) {
      setServerError(error.message);
      setIsGitHubLoading(false);
    }
  }

  if (success) {
    return (
      <AuthCard
        title="Check your email"
        description="We sent a confirmation link to your email address. Open it to activate your account."
      >
        <MailCheck className="size-8 text-success" aria-hidden="true" />
        <Link href="/auth/login" className={authSecondaryClass}>
          Back to sign in
        </Link>
      </AuthCard>
    );
  }

  return (
    <AuthCard
      title="Create an account"
      description="Save every session, build your knowledge graph and schedule research."
    >
      <form onSubmit={handleSubmit(onSubmit)} className="flex flex-col gap-[18px]" noValidate>
        {serverError && (
          <div
            role="alert"
            className="flex items-start gap-2 rounded-xl border border-destructive/50 bg-destructive/10 px-3 py-2.5 text-sm text-destructive"
          >
            <AlertCircle className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
            <span>{serverError}</span>
          </div>
        )}
        <AuthField
          id="signup-email"
          label="Email"
          icon={Mail}
          type="email"
          placeholder="you@example.com"
          autoComplete="email"
          error={errors.email?.message}
          {...register("email")}
        />
        <div className="flex flex-col gap-2">
          <AuthField
            id="signup-password"
            label="Password"
            icon={Lock}
            type="password"
            placeholder="At least 8 characters"
            autoComplete="new-password"
            error={errors.password?.message}
            {...register("password")}
          />
          {password.length > 0 && (
            <div className="space-y-2 pt-1">
              <div className="flex gap-1" aria-hidden="true">
                {PASSWORD_CHECKS.map((_, i) => (
                  <div
                    key={i}
                    className={cn(
                      "h-1 flex-1 rounded-full transition-colors",
                      i < strength ? STRENGTH_COLORS[strength - 1] : "bg-raised",
                    )}
                  />
                ))}
              </div>
              <p className="text-xs text-muted-foreground" aria-live="polite">
                Strength: {strength > 0 ? STRENGTH_LABELS[strength - 1] : "Too short"}
              </p>
              <ul className="grid grid-cols-2 gap-1">
                {PASSWORD_CHECKS.map((check) => {
                  const passed = check.test(password);
                  return (
                    <li
                      key={check.label}
                      className={cn(
                        "flex items-center gap-1.5 text-xs",
                        passed ? "text-success" : "text-muted-foreground",
                      )}
                    >
                      {passed ? (
                        <Check className="size-3" aria-hidden="true" />
                      ) : (
                        <X className="size-3" aria-hidden="true" />
                      )}
                      {check.label}
                    </li>
                  );
                })}
              </ul>
            </div>
          )}
        </div>
        <AuthField
          id="signup-confirm"
          label="Confirm password"
          icon={Lock}
          type="password"
          placeholder="Type it again"
          autoComplete="new-password"
          error={errors.confirmPassword?.message}
          {...register("confirmPassword")}
        />
        <button type="submit" className={authPrimaryClass} disabled={isSubmitting}>
          {isSubmitting && <Loader2 className="size-4 animate-spin" aria-hidden="true" />}
          {isSubmitting ? "Creating account…" : "Create account"}
        </button>
      </form>

      <AuthDivider />

      <button
        type="button"
        className={authSecondaryClass}
        onClick={handleGitHub}
        disabled={isGitHubLoading || isSubmitting}
      >
        {isGitHubLoading ? (
          <Loader2 className="size-4 animate-spin" aria-hidden="true" />
        ) : (
          <Github className="size-4" aria-hidden="true" />
        )}
        Continue with GitHub
      </button>

      <p className="mt-1 text-center text-[13px] text-muted-foreground">
        Already have an account?{" "}
        <Link href="/auth/login" className={authLinkClass}>
          Sign in
        </Link>
      </p>
    </AuthCard>
  );
}
