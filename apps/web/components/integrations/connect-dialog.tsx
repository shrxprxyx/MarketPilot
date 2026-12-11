"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { useState } from "react";
import { useForm } from "react-hook-form";
import { toast } from "sonner";
import { Field, FormError } from "@/components/auth/auth-card";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { ApiError } from "@/lib/api/problem";
import { wordpressSchema, type ProviderInfo, type WordPressValues } from "@/lib/integrations";
import { useConnectIntegration } from "@/lib/queries/integrations";

const EMPTY: WordPressValues = { site_url: "", username: "", application_password: "" };

/** Asks for a provider's credentials. The fields are write-only: they are cleared when the dialog
 * closes, and nothing the API sends back ever fills them. */
export function ConnectDialog({
  info,
  open,
  onOpenChange,
}: {
  info: ProviderInfo;
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  const connect = useConnectIntegration();
  const [serverError, setServerError] = useState<string | null>(null);
  const {
    register,
    handleSubmit,
    reset,
    formState: { errors, isSubmitting },
  } = useForm<WordPressValues>({ resolver: zodResolver(wordpressSchema), defaultValues: EMPTY });

  function close(next: boolean) {
    onOpenChange(next);
    if (!next) {
      reset(EMPTY);
      setServerError(null);
    }
  }

  async function submit(values: WordPressValues) {
    setServerError(null);
    try {
      await connect.mutateAsync({ provider: info.provider, credentials: values });
      toast.success(`${info.name} connected`);
      close(false);
    } catch (e) {
      setServerError(e instanceof ApiError ? e.detail : "Something went wrong. Please try again.");
    }
  }

  return (
    <Dialog open={open} onOpenChange={close}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>Connect {info.name}</DialogTitle>
          <DialogDescription>{info.help}</DialogDescription>
        </DialogHeader>
        <form noValidate onSubmit={handleSubmit(submit)} className="flex flex-col gap-4">
          {info.fields.map((f) => (
            <Field
              key={f.name}
              id={`${info.provider}-${f.name}`}
              label={f.label}
              type={f.type}
              placeholder={f.placeholder}
              autoComplete="off"
              error={errors[f.name]?.message}
              {...register(f.name)}
            />
          ))}
          <FormError message={serverError} />
          <Button type="submit" size="lg" className="h-11 w-full" disabled={isSubmitting}>
            {isSubmitting ? `Checking ${info.name}…` : `Connect ${info.name}`}
          </Button>
        </form>
      </DialogContent>
    </Dialog>
  );
}
