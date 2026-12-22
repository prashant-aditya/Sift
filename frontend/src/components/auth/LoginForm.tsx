"use client";

import { useState } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useForm } from "react-hook-form";
import { z } from "zod";
import { zodResolver } from "@hookform/resolvers/zod";
import { AlertCircle, Github, Loader2, Lock, Mail } from "lucide-react";
import { useAuth } from "@/hooks/useAuth";
import { safeRedirect } from "@/lib/safe-redirect";
import {
  AuthCard,
  AuthDivider,
  AuthField,
  authLinkClass,
  authPrimaryClass,
  authSecondaryClass,
} from "@/components/auth/AuthLayout";

const loginSchema = z.object({
  email: z.string().email("Please enter a valid email address"),
  password: z.string().min(6, "Password must be at least 6 characters"),
});

type LoginValues = z.infer<typeof loginSchema>;

export function LoginForm() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const redirectTo = safeRedirect(searchParams.get("redirect"));
  const { signIn, signInWithGitHub } = useAuth();
  const [serverError, setServerError] = useState<string | null>(null);
  const [isGitHubLoading, setIsGitHubLoading] = useState(false);

  const {
    register,
    handleSubmit,
    formState: { errors, isSubmitting },
  } = useForm<LoginValues>({
    resolver: zodResolver(loginSchema),
    defaultValues: { email: "", password: "" },
  });

  async function onSubmit(data: LoginValues) {
    setServerError(null);
    const { error } = await signIn(data.email, data.password);
    if (error) {
      setServerError(error.message);
    } else {
      router.push(redirectTo);
      router.refresh();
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

  return (
    <AuthCard
      title="Welcome back"
      description="Sign in to save sessions and build your knowledge graph."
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
          id="login-email"
          label="Email"
          icon={Mail}
          type="email"
          placeholder="you@example.com"
          autoComplete="email"
          error={errors.email?.message}
          {...register("email")}
        />
        <AuthField
          id="login-password"
          label="Password"
          icon={Lock}
          type="password"
          placeholder="Your password"
          autoComplete="current-password"
          error={errors.password?.message}
          {...register("password")}
        />
        <button type="submit" className={authPrimaryClass} disabled={isSubmitting}>
          {isSubmitting && <Loader2 className="size-4 animate-spin" aria-hidden="true" />}
          {isSubmitting ? "Signing in…" : "Sign in"}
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
        New here?{" "}
        <Link href="/auth/signup" className={authLinkClass}>
          Create an account
        </Link>
      </p>
      <p className="border-t pt-3.5 text-center text-xs leading-normal text-muted-foreground">
        You can also{" "}
        <Link href="/" className={authLinkClass}>
          research without an account
        </Link>
        ; sessions then stay in this browser only.
      </p>
    </AuthCard>
  );
}
