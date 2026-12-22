"use client";

import { useEffect, useState } from "react";
import { Github, Loader2 } from "lucide-react";
import { authSecondaryClass } from "@/components/auth/AuthLayout";
import { useAuth } from "@/hooks/useAuth";
import { safeRedirect } from "@/lib/safe-redirect";
import { SOCIAL_PROVIDER_NAMES, type SocialProvider } from "@/lib/social-auth";

const PROVIDERS: SocialProvider[] = ["google", "github"];

/** Google's own mark: its brand rules ask for these four colours on any background. */
function GoogleMark() {
  return (
    <svg viewBox="0 0 48 48" className="size-4" aria-hidden="true">
      <path
        fill="#EA4335"
        d="M24 9.5c3.54 0 6.71 1.22 9.21 3.6l6.85-6.85C35.9 2.38 30.47 0 24 0 14.62 0 6.51 5.38 2.56 13.22l7.98 6.19C12.43 13.72 17.74 9.5 24 9.5z"
      />
      <path
        fill="#4285F4"
        d="M46.98 24.55c0-1.57-.15-3.09-.38-4.55H24v9.02h12.94c-.58 2.96-2.26 5.48-4.78 7.18l7.73 6c4.51-4.18 7.09-10.36 7.09-17.65z"
      />
      <path
        fill="#FBBC05"
        d="M10.53 28.59c-.48-1.45-.76-2.99-.76-4.59s.27-3.14.76-4.59l-7.98-6.19C.92 16.46 0 20.12 0 24c0 3.88.92 7.54 2.56 10.78l7.97-6.19z"
      />
      <path
        fill="#34A853"
        d="M24 48c6.48 0 11.93-2.13 15.89-5.81l-7.73-6c-2.15 1.45-4.92 2.3-8.16 2.3-6.26 0-11.57-4.22-13.47-9.91l-7.98 6.19C6.51 42.62 14.62 48 24 48z"
      />
    </svg>
  );
}

interface SocialSignInProps {
  /** True while the email form is being sent. */
  disabled: boolean;
  /** Shows the message above the form; null clears it. */
  onError: (message: string | null) => void;
}

/** "Continue with Google" and "Continue with GitHub", for both auth forms. */
export function SocialSignIn({ disabled, onError }: SocialSignInProps) {
  const { signInWithProvider } = useAuth();
  const [pending, setPending] = useState<SocialProvider | null>(null);

  // Pressing Back on the provider's page can restore this one as it was left,
  // with both buttons disabled.
  useEffect(() => {
    const reset = (event: PageTransitionEvent) => {
      if (event.persisted) setPending(null);
    };
    window.addEventListener("pageshow", reset);
    return () => window.removeEventListener("pageshow", reset);
  }, []);

  async function start(provider: SocialProvider) {
    onError(null);
    setPending(provider);
    const next = safeRedirect(new URLSearchParams(window.location.search).get("redirect"));
    const { error } = await signInWithProvider(provider, next);
    if (error) {
      onError(error.message);
      setPending(null);
    }
  }

  return (
    <div className="flex flex-col gap-3">
      {PROVIDERS.map((provider) => (
        <button
          key={provider}
          type="button"
          className={authSecondaryClass}
          onClick={() => start(provider)}
          disabled={disabled || pending !== null}
        >
          {pending === provider ? (
            <Loader2 className="size-4 animate-spin" aria-hidden="true" />
          ) : provider === "google" ? (
            <GoogleMark />
          ) : (
            <Github className="size-4" aria-hidden="true" />
          )}
          Continue with {SOCIAL_PROVIDER_NAMES[provider]}
        </button>
      ))}
    </div>
  );
}
