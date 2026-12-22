"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import type { User, AuthError } from "@supabase/supabase-js";
import { createClient, isProviderEnabled, isSupabaseConfigured } from "@/lib/supabase";
import { getCurrentSession, subscribeToSession } from "@/lib/auth-session";
import { rememberAuthNext, SOCIAL_PROVIDER_NAMES, type SocialProvider } from "@/lib/social-auth";

interface UseAuthReturn {
  user: User | null;
  isLoading: boolean;
  isAuthenticated: boolean;
  isConfigured: boolean;
  signIn: (email: string, password: string) => Promise<{ error: AuthError | null }>;
  signUp: (email: string, password: string) => Promise<{ error: AuthError | null }>;
  /** Leaves for the provider's page; `next` is the path on this site to come back to. */
  signInWithProvider: (provider: SocialProvider, next: string) => Promise<{ error: AuthError | null }>;
  signOut: () => Promise<void>;
}

const NOT_CONFIGURED_ERROR = {
  message: "Supabase is not configured. Set NEXT_PUBLIC_SUPABASE_URL and NEXT_PUBLIC_SUPABASE_ANON_KEY.",
  name: "AuthError",
  status: 0,
} as AuthError;

export function useAuth(): UseAuthReturn {
  const [user, setUser] = useState<User | null>(null);
  const configured = isSupabaseConfigured();

  const supabase = useMemo(() => createClient(), []);
  const [isLoading, setIsLoading] = useState(() => !!supabase);

  useEffect(() => {
    if (!supabase) {
      return;
    }

    let active = true;
    getCurrentSession().then((session) => {
      if (!active) return;
      setUser(session?.user ?? null);
      setIsLoading(false);
    });

    const unsubscribe = subscribeToSession((session) => {
      setUser(session?.user ?? null);
      setIsLoading(false);
    });

    return () => {
      active = false;
      unsubscribe();
    };
  }, [supabase]);

  const signIn = useCallback(
    async (email: string, password: string) => {
      if (!supabase) return { error: NOT_CONFIGURED_ERROR };
      const { error } = await supabase.auth.signInWithPassword({
        email,
        password,
      });
      return { error };
    },
    [supabase],
  );

  const signUp = useCallback(
    async (email: string, password: string) => {
      if (!supabase) return { error: NOT_CONFIGURED_ERROR };
      const { error } = await supabase.auth.signUp({
        email,
        password,
        options: {
          emailRedirectTo: `${window.location.origin}/auth/callback`,
        },
      });
      return { error };
    },
    [supabase],
  );

  const signInWithProvider = useCallback(
    async (provider: SocialProvider, next: string) => {
      if (!supabase) return { error: NOT_CONFIGURED_ERROR };
      if (!(await isProviderEnabled(provider))) {
        const message = `${SOCIAL_PROVIDER_NAMES[provider]} sign-in isn't available yet. Use your email and password instead.`;
        return { error: { message, name: "AuthError", status: 0 } as AuthError };
      }
      rememberAuthNext(next);
      const { error } = await supabase.auth.signInWithOAuth({
        provider,
        options: {
          redirectTo: `${window.location.origin}/auth/callback`,
        },
      });
      return { error };
    },
    [supabase],
  );

  const signOut = useCallback(async () => {
    if (!supabase) return;
    await supabase.auth.signOut();
    setUser(null);
  }, [supabase]);

  return {
    user,
    isLoading,
    isAuthenticated: !!user,
    isConfigured: configured,
    signIn,
    signUp,
    signInWithProvider,
    signOut,
  };
}
