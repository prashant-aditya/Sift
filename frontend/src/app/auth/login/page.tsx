import { Suspense } from "react";
import { AuthLayout } from "@/components/auth/AuthLayout";
import { LoginForm } from "@/components/auth/LoginForm";
import { Skeleton } from "@/components/ui/skeleton";

export const metadata = {
  title: "Sign in — Sift",
  description: "Sign in to your Sift account to access your research sessions.",
};

function LoginFormFallback() {
  return (
    <div className="glass-panel flex w-full max-w-[400px] flex-col gap-4 p-8">
      <Skeleton className="h-9 w-48" />
      <Skeleton className="h-4 w-64" />
      <Skeleton className="h-11 w-full" />
      <Skeleton className="h-11 w-full" />
      <Skeleton className="h-11 w-full" />
    </div>
  );
}

export default function LoginPage() {
  return (
    <AuthLayout>
      <Suspense fallback={<LoginFormFallback />}>
        <LoginForm />
      </Suspense>
    </AuthLayout>
  );
}
