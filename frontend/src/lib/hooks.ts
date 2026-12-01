"use client";

import { useMutation, useQuery, useQueryClient, type QueryKey } from "@tanstack/react-query";
import { useEffect, useRef } from "react";
import { toast } from "sonner";

import { api, errorMessage, type RequestOptions } from "@/lib/api";
import type { Job } from "@/lib/types";

/** Polls a background job until it finishes, then calls onDone/onError once. */
export function useJob(jobId: string | null | undefined, handlers: { onDone?: (job: Job) => void; onError?: (job: Job) => void } = {}) {
  const fired = useRef<string | null>(null);
  const h = useRef(handlers);
  useEffect(() => {
    h.current = handlers;
  });
  const q = useQuery({
    queryKey: ["job", jobId],
    queryFn: () => api<Job>(`/jobs/${jobId}`),
    enabled: !!jobId,
    refetchInterval: (query) => {
      const s = query.state.data?.status;
      return s === "succeeded" || s === "failed" ? false : 1500;
    },
  });
  useEffect(() => {
    const job = q.data;
    if (!job || fired.current === job.id) return;
    if (job.status === "succeeded") {
      fired.current = job.id;
      h.current.onDone?.(job);
    } else if (job.status === "failed") {
      fired.current = job.id;
      h.current.onError?.(job);
    }
  }, [q.data]);
  return q.data;
}

/** Mutation helper: calls the API, shows a toast on error (and optionally success), invalidates keys. */
export function useApiMutation<TBody = unknown, TResult = unknown>(
  path: string | ((body: TBody) => string),
  opts: {
    method?: string;
    invalidate?: QueryKey[];
    success?: string | ((r: TResult) => string | undefined);
    onSuccess?: (r: TResult, body: TBody) => void;
    silentError?: boolean;
  } = {},
) {
  const qc = useQueryClient();
  return useMutation<TResult, Error, TBody>({
    mutationFn: (body: TBody) => {
      const p = typeof path === "function" ? path(body) : path;
      const o: RequestOptions = { method: opts.method ?? "POST" };
      if (o.method !== "DELETE" && body !== undefined) o.body = body;
      return api<TResult>(p, o);
    },
    onSuccess: (r, body) => {
      for (const k of opts.invalidate ?? []) qc.invalidateQueries({ queryKey: k });
      const msg = typeof opts.success === "function" ? opts.success(r) : opts.success;
      if (msg) toast.success(msg);
      opts.onSuccess?.(r, body);
    },
    onError: (err) => {
      if (!opts.silentError) toast.error(errorMessage(err));
    },
  });
}
