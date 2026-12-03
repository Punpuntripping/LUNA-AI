import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import type { CreateTemplateRequest, TemplateListResponse, UpdateTemplateRequest } from "@contracts";

import { createTemplate, deleteTemplate, getTemplate, listTemplates, updateTemplate } from "@/api/templates";

import { templateKeys } from "./keys";
import { withoutTemplate } from "./templates-model";

export { templateKeys } from "./keys";

// قوالبي server state — port of the web's hooks/use-templates.ts: same
// endpoints, same keys, same cache rules.

/** قوالبي; `q` (already past the 3-character floor) ranks it by BM25. The
 *  previous cards stay on screen while the next term loads. */
export function useTemplates(q = "") {
  const term = q.trim();
  return useQuery({
    queryKey: templateKeys.list(term),
    queryFn: () => listTemplates(term),
    placeholderData: keepPreviousData,
  });
}

export function useTemplate(templateId: string | undefined) {
  return useQuery({
    queryKey: templateKeys.detail(templateId ?? ""),
    queryFn: () => getTemplate(templateId ?? ""),
    enabled: !!templateId,
  });
}

export function useCreateTemplate() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (data: CreateTemplateRequest) => createTemplate(data),
    onSuccess: (created) => {
      qc.setQueryData(templateKeys.detail(created.template_id), created);
      void qc.invalidateQueries({ queryKey: templateKeys.lists() });
    },
  });
}

export function useUpdateTemplate() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ templateId, data }: { templateId: string; data: UpdateTemplateRequest }) => updateTemplate(templateId, data),
    onSuccess: (updated) => {
      qc.setQueryData(templateKeys.detail(updated.template_id), updated);
      void qc.invalidateQueries({ queryKey: templateKeys.lists() });
    },
  });
}

/** Optimistic on the UNFILTERED list only (a search page's order is the
 *  server's); the invalidate refetches every list, searches included. */
export function useDeleteTemplate() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (templateId: string) => deleteTemplate(templateId),
    onSuccess: (_data, templateId) => {
      qc.setQueryData<TemplateListResponse>(templateKeys.list(), (prev) => withoutTemplate(prev, templateId));
      void qc.invalidateQueries({ queryKey: templateKeys.lists() });
    },
  });
}
