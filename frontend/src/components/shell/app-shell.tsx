"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useState, type ReactNode } from "react";

import { Wordmark } from "@/components/brand/wordmark";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent } from "@/components/ui/dialog";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Spinner } from "@/components/ui/spinner";
import { cn } from "@/lib/cn";
import { PRODUCT_NAME } from "@/lib/product";
import { useCan } from "@/lib/session/me";

import { useAccountActions } from "./account";
import { icons } from "./icons";
import { isActive, navFor, type NavItem } from "./nav";

/**
 * The signed-in frame.
 * - From lg (1024px): a sidebar with the business, the navigation in two
 *   groups (the day, the setup) and the user menu at the bottom.
 * - On phones and tablets: a top bar with the business, and a bottom tab bar
 *   with Today, Calendar, Bookings and More. More opens a sheet with the rest
 *   and the account actions. The bottom bar sits in the thumb's reach, which
 *   matters because owners check their day on the phone.
 */
export function AppShell({ children }: { children: ReactNode }) {
  const pathname = usePathname();
  const account = useAccountActions();
  const nav = navFor(useCan().manage);

  return (
    <div className="min-h-dvh lg:grid lg:grid-cols-[16rem_minmax(0,1fr)]">
      {/* Desktop sidebar */}
      <aside className="sticky top-0 hidden h-dvh flex-col border-r border-rule bg-paper lg:flex">
        <div className="flex flex-col gap-2 px-3 pt-3 pb-2">
          <Link href="/dashboard" className="w-fit rounded-md">
            <Wordmark />
          </Link>
          <div className="flex flex-col gap-0.5">
            <p className="font-display text-xl leading-tight text-ink">{account.me.tenant.name}</p>
            <div>
              <Badge>{account.roleName}</Badge>
            </div>
          </div>
        </div>
        <nav aria-label="Main" className="flex flex-1 flex-col gap-2 overflow-y-auto px-1.5 py-1">
          <NavGroup label="Your day" items={nav.filter((item) => item.group === "day")} pathname={pathname} />
          <NavGroup label="Set up" items={nav.filter((item) => item.group === "setup")} pathname={pathname} />
        </nav>
        <div className="border-t border-rule p-1.5">
          <UserMenu account={account} />
        </div>
      </aside>

      {/* Phone top bar */}
      <header className="sticky top-0 z-20 flex h-7 items-center justify-between gap-2 border-b border-rule bg-paper px-2 lg:hidden">
        <div className="flex min-w-0 flex-col">
          <p className="truncate font-display text-lg leading-tight text-ink">{account.me.tenant.name}</p>
          <p className="text-xs text-ink-muted">{account.roleName}</p>
        </div>
        <Link href="/dashboard" className="shrink-0 rounded-md" aria-label={`${PRODUCT_NAME}, go to Today`}>
          <Wordmark className="[&>span]:hidden" />
        </Link>
      </header>

      <main id="main" tabIndex={-1} className="min-w-0 px-2 pt-3 pb-12 outline-none sm:px-3 lg:px-6 lg:pt-5 lg:pb-8">
        <div className="mx-auto flex max-w-[64rem] flex-col gap-4">{children}</div>
      </main>

      <PhoneTabBar pathname={pathname} account={account} />
    </div>
  );
}

function NavGroup({ label, items, pathname }: { label: string; items: NavItem[]; pathname: string }) {
  return (
    <div className="flex flex-col gap-0.5">
      <p className="px-1.5 text-xs font-medium tracking-wide text-ink-muted uppercase">{label}</p>
      <ul className="flex flex-col">
        {items.map((item) => (
          <li key={item.href}>
            <NavLink item={item} active={isActive(item, pathname)} />
          </li>
        ))}
      </ul>
    </div>
  );
}

function NavLink({ item, active, onNavigate }: { item: NavItem; active: boolean; onNavigate?: () => void }) {
  return (
    <Link
      href={item.href}
      aria-current={active ? "page" : undefined}
      {...(onNavigate ? { onClick: onNavigate } : {})}
      className={cn(
        "relative flex h-5 items-center gap-1.5 rounded-md px-1.5 text-base text-ink transition-colors duration-150 hover:bg-sunken",
        active && "bg-accent-soft font-medium",
      )}
    >
      {/* The current page carries the indigo thread. */}
      {active && <span aria-hidden="true" className="absolute inset-y-1 left-0 w-0.5 rounded-full bg-accent" />}
      <span className={cn("text-ink-muted", active && "text-accent")}>{icons[item.icon]}</span>
      {item.label}
    </Link>
  );
}

type Account = ReturnType<typeof useAccountActions>;

function UserMenu({ account }: { account: Account }) {
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <button
          type="button"
          className="flex w-full items-center justify-between gap-1 rounded-md px-1.5 py-1 text-left hover:bg-sunken"
        >
          <span className="flex min-w-0 flex-col">
            <span className="truncate text-sm text-ink">{account.me.email}</span>
            <span className="text-xs text-ink-muted">Account and businesses</span>
          </span>
          <svg width="12" height="12" viewBox="0 0 12 12" fill="none" aria-hidden="true" className="shrink-0 text-ink-muted">
            <path d="M3 7.5 6 4.5 9 7.5" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" />
          </svg>
        </button>
      </DropdownMenuTrigger>
      <DropdownMenuContent side="top" className="w-[15rem]">
        <DropdownMenuLabel>Signed in to</DropdownMenuLabel>
        <div className="px-1 pb-0.5 text-sm">
          <p className="font-medium text-ink">{account.me.tenant.name}</p>
          <p className="text-ink-muted">{account.roleName}</p>
        </div>
        {account.others.length > 0 && (
          <>
            <DropdownMenuSeparator />
            <DropdownMenuLabel>Switch business</DropdownMenuLabel>
            {account.others.map((tenant) => (
              <DropdownMenuItem key={tenant.id} onSelect={() => void account.switchTo(tenant.id)} disabled={account.busy !== null}>
                <span className="flex flex-1 flex-col">
                  <span>{tenant.name}</span>
                  <span className="text-xs text-ink-muted">{tenant.role === "owner" ? "Owner" : tenant.role === "manager" ? "Manager" : "Staff"}</span>
                </span>
                {account.busy === tenant.id && <Spinner />}
              </DropdownMenuItem>
            ))}
          </>
        )}
        <DropdownMenuSeparator />
        <DropdownMenuItem onSelect={account.createBusiness} disabled={account.busy !== null}>
          Create a business
        </DropdownMenuItem>
        <DropdownMenuItem onSelect={() => void account.logout()} disabled={account.busy !== null}>
          Log out
          {account.busy === "logout" && <Spinner />}
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

function PhoneTabBar({ pathname, account }: { pathname: string; account: Account }) {
  const [moreOpen, setMoreOpen] = useState(false);
  const nav = navFor(useCan().manage);
  const primary = nav.filter((item) => item.primary);
  const rest = nav.filter((item) => !item.primary);
  const moreActive = rest.some((item) => isActive(item, pathname));

  return (
    <>
      <nav
        aria-label="Main"
        className="fixed inset-x-0 bottom-0 z-20 border-t border-rule bg-paper pb-[env(safe-area-inset-bottom)] lg:hidden"
      >
        <ul className="grid grid-cols-4">
          {primary.map((item) => {
            const active = isActive(item, pathname);
            return (
              <li key={item.href}>
                <Link
                  href={item.href}
                  aria-current={active ? "page" : undefined}
                  className={cn(
                    "flex h-7 flex-col items-center justify-center gap-0.5 text-xs text-ink-muted",
                    active && "font-medium text-accent",
                  )}
                >
                  {icons[item.icon]}
                  {item.label}
                </Link>
              </li>
            );
          })}
          <li>
            <button
              type="button"
              onClick={() => setMoreOpen(true)}
              aria-haspopup="dialog"
              className={cn(
                "flex h-7 w-full flex-col items-center justify-center gap-0.5 text-xs text-ink-muted",
                moreActive && "font-medium text-accent",
              )}
            >
              {icons.more}
              More
            </button>
          </li>
        </ul>
      </nav>

      <Dialog open={moreOpen} onOpenChange={setMoreOpen}>
        <DialogContent title={account.me.tenant.name} description={`${account.roleName} · ${account.me.email}`}>
          <nav aria-label="More">
            <ul className="flex flex-col">
              {rest.map((item) => (
                <li key={item.href}>
                  <NavLink item={item} active={isActive(item, pathname)} onNavigate={() => setMoreOpen(false)} />
                </li>
              ))}
            </ul>
          </nav>
          {account.others.length > 0 && (
            <div className="flex flex-col gap-1 border-t border-rule pt-2">
              <p className="text-xs font-medium tracking-wide text-ink-muted uppercase">Switch business</p>
              {account.others.map((tenant) => (
                <Button
                  key={tenant.id}
                  variant="secondary"
                  loading={account.busy === tenant.id}
                  disabled={account.busy !== null && account.busy !== tenant.id}
                  onClick={() => {
                    void account.switchTo(tenant.id).then(() => setMoreOpen(false));
                  }}
                >
                  {tenant.name}
                </Button>
              ))}
            </div>
          )}
          <div className="flex flex-wrap gap-1 border-t border-rule pt-2">
            <Button variant="ghost" onClick={account.createBusiness} disabled={account.busy !== null}>
              Create a business
            </Button>
            <Button variant="ghost" onClick={() => void account.logout()} loading={account.busy === "logout"}>
              Log out
            </Button>
          </div>
        </DialogContent>
      </Dialog>
    </>
  );
}
