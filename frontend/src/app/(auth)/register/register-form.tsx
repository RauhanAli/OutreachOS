"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useState } from "react";
import { useForm } from "react-hook-form";
import { z } from "zod";

import { AuthCard, FormError, safeNext } from "@/components/auth/form-bits";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { api, errorMessage, setWorkspaceId } from "@/lib/api";
import { PASSWORD_HINT, passwordProblem } from "@/lib/password";
import type { Session } from "@/lib/types";

const schema = z.object({
  full_name: z.string().trim().min(1, "Enter your name").max(200),
  company_name: z.string().trim().max(200),
  email: z.email("Enter a valid email"),
  password: z.string().max(200).superRefine((v, ctx) => {
    const p = passwordProblem(v);
    if (p) ctx.addIssue({ code: "custom", message: p });
  }),
});

export function RegisterForm() {
  const router = useRouter();
  const params = useSearchParams();
  const [error, setError] = useState<string | null>(null);
  const { register, handleSubmit, formState } = useForm<z.infer<typeof schema>>({
    resolver: zodResolver(schema),
    defaultValues: { company_name: "" },
  });

  const onSubmit = handleSubmit(async (values) => {
    setError(null);
    try {
      const s = await api<Session>("/auth/register", { method: "POST", body: values, noWorkspace: true });
      if (s.workspaces[0]) setWorkspaceId(s.workspaces[0].id);
      const next = params.get("next");
      router.replace(next ? safeNext(next) : "/app/research?tab=profile&welcome=1");
      router.refresh();
    } catch (e) {
      setError(errorMessage(e));
    }
  });

  const err = formState.errors;
  return (
    <AuthCard
      title="Create your account"
      description="Start a 14-day free trial. No credit card required."
      footer={<>Already have an account? <Link href="/login" className="font-medium text-foreground hover:underline">Sign in</Link></>}
    >
      <form onSubmit={onSubmit} className="space-y-4" noValidate>
        <FormError message={error} />
        <div className="space-y-1.5">
          <Label htmlFor="full_name">Your name</Label>
          <Input id="full_name" autoComplete="name" aria-invalid={!!err.full_name} {...register("full_name")} />
          {err.full_name && <p className="text-xs text-destructive">{err.full_name.message}</p>}
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="company_name">Company</Label>
          <Input id="company_name" autoComplete="organization" placeholder="Optional" {...register("company_name")} />
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="email">Work email</Label>
          <Input id="email" type="email" autoComplete="email" aria-invalid={!!err.email} {...register("email")} />
          {err.email && <p className="text-xs text-destructive">{err.email.message}</p>}
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="password">Password</Label>
          <Input id="password" type="password" autoComplete="new-password" aria-invalid={!!err.password} {...register("password")} />
          <p className={err.password ? "text-xs text-destructive" : "text-xs text-muted-foreground"}>
            {err.password?.message ?? PASSWORD_HINT}
          </p>
        </div>
        <Button type="submit" className="w-full" size="lg" disabled={formState.isSubmitting}>
          {formState.isSubmitting ? "Creating account…" : "Create account"}
        </Button>
        <p className="text-center text-xs text-muted-foreground">
          By continuing you agree to send only to contacts you have a lawful basis to email.
        </p>
      </form>
    </AuthCard>
  );
}
