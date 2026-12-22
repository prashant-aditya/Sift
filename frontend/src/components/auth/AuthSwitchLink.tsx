"use client";

import { Suspense } from "react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { authLinkClass } from "@/components/auth/AuthLayout";

interface AuthSwitchLinkProps {
  href: "/auth/login" | "/auth/signup";
  children: string;
}

function LinkWithRedirect({ href, children }: AuthSwitchLinkProps) {
  const redirect = useSearchParams().get("redirect");
  return (
    <Link href={redirect ? `${href}?redirect=${encodeURIComponent(redirect)}` : href} className={authLinkClass}>
      {children}
    </Link>
  );
}

/** Goes to the other auth form and keeps the page to return to after signing in. */
export function AuthSwitchLink(props: AuthSwitchLinkProps) {
  return (
    <Suspense
      fallback={
        <Link href={props.href} className={authLinkClass}>
          {props.children}
        </Link>
      }
    >
      <LinkWithRedirect {...props} />
    </Suspense>
  );
}
