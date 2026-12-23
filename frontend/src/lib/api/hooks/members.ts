"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { useCan, useMe } from "../../session/me";
import { tenantKey } from "../../query-keys";
import { api, unwrap } from "../client";
import { ApiError, userMessage } from "../errors";
import type { InvitationIn, MemberPatch } from "../types";

/** Everyone with a login here. Owners and managers only, so staff never ask. */
export function useMembers() {
  const me = useMe();
  const can = useCan();
  return useQuery({
    queryKey: tenantKey(me.tenant.id, "members"),
    queryFn: () => unwrap(api.GET("/members")),
    enabled: can.manage,
  });
}

/** Invitations someone can still act on: pending, and expired ones that can be sent again. */
export function useInvitations() {
  const me = useMe();
  const can = useCan();
  return useQuery({
    queryKey: tenantKey(me.tenant.id, "invitations"),
    queryFn: () => unwrap(api.GET("/invitations")),
    enabled: can.manage,
  });
}

/** A member change can close invitations and unlink a team member, so all three lists reload. */
function useInvalidateTeam() {
  const me = useMe();
  const queryClient = useQueryClient();
  return () =>
    Promise.all(["members", "invitations", "staff"].map((name) => queryClient.invalidateQueries({ queryKey: tenantKey(me.tenant.id, name) })));
}

export function useInvite() {
  const invalidate = useInvalidateTeam();
  return useMutation({
    mutationFn: (body: InvitationIn) => unwrap(api.POST("/invitations", { body })),
    onSuccess: invalidate,
  });
}

export function useResendInvitation() {
  const invalidate = useInvalidateTeam();
  return useMutation({
    mutationFn: (id: string) => unwrap(api.POST("/invitations/{invitation_id}/resend", { params: { path: { invitation_id: id } } })),
    onSettled: invalidate, // also after a refusal: someone else may have just accepted or revoked it
  });
}

export function useRevokeInvitation() {
  const invalidate = useInvalidateTeam();
  return useMutation({
    mutationFn: (id: string) => unwrap(api.POST("/invitations/{invitation_id}/revoke", { params: { path: { invitation_id: id } } })),
    onSettled: invalidate,
  });
}

export function useChangeRole(userId: string) {
  const invalidate = useInvalidateTeam();
  return useMutation({
    mutationFn: (body: MemberPatch) => unwrap(api.PATCH("/members/{user_id}", { params: { path: { user_id: userId } }, body })),
    onSuccess: invalidate,
  });
}

export function useRemoveMember() {
  const invalidate = useInvalidateTeam();
  return useMutation({
    mutationFn: (userId: string) => unwrap(api.DELETE("/members/{user_id}", { params: { path: { user_id: userId } } })),
    onSettled: invalidate,
  });
}

/** The invitation limits are daily, so "try again in 80000 seconds" becomes hours. */
export function inviteErrorMessage(error: unknown): string {
  if (error instanceof ApiError && error.status === 429) {
    const hours = Math.ceil((error.retryAfterSeconds ?? 24 * 3600) / 3600);
    return `Too many invitations were sent today. Try again in about ${hours} hour${hours === 1 ? "" : "s"}.`;
  }
  return userMessage(error);
}
