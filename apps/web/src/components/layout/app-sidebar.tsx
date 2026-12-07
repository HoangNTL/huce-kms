"use client"

import * as React from "react"
import Link from "next/link"
import { usePathname, useRouter } from "next/navigation"
import {
  LayoutDashboard,
  Users,
  FileText,
  FolderTree,
  Globe,
  Plus,
  MessageSquare,
  History,
  Trash2,
} from "lucide-react"
import { Button } from "@/components/ui/button"
import { toast } from "@/components/ui/sonner"
import { ConfirmDialog } from "@/components/shared/confirm-dialog"
import { useSidebarStore } from "@/stores/use-sidebar-store"
import { useAuthStore } from "@/stores/use-auth-store"
import { useChatStore } from "@/stores/use-chat-store"
import { ROUTES } from "@/constants/routes"
import { cn } from "@/lib/utils"

const adminNavItems = [
  {
    title: "Dashboard",
    href: ROUTES.ADMIN.DASHBOARD,
    icon: LayoutDashboard,
  },
  {
    title: "Người dùng",
    href: ROUTES.ADMIN.USERS,
    icon: Users,
  },
  {
    title: "Tài liệu",
    href: ROUTES.ADMIN.DOCUMENTS,
    icon: FileText,
  },
  {
    title: "Danh mục",
    href: ROUTES.ADMIN.CATEGORIES,
    icon: FolderTree,
  },
  {
    title: "Thu thập dữ liệu",
    href: ROUTES.ADMIN.CRAWLER,
    icon: Globe,
  },
]

const crawlerSubnavItems = [
  { title: "Thu thập", href: ROUTES.ADMIN.CRAWLER },
  { title: "Nguồn", href: ROUTES.ADMIN.CRAWLER_SOURCES },
  { title: "Lịch sử", href: ROUTES.ADMIN.CRAWLER_HISTORY },
]

export function AppSidebar() {
  const pathname = usePathname()
  const router = useRouter()
  const { isUserCollapsed, isAdminCollapsed } = useSidebarStore()
  const isAuthenticated = useAuthStore((s) => s.isAuthenticated)

  const isAdminContext = pathname.startsWith("/admin")
  const isCollapsed = isAdminContext ? isAdminCollapsed : isUserCollapsed

  const conversations = useChatStore((s) => s.conversations)
  const fetchConversations = useChatStore((s) => s.fetchConversations)
  const deleteConversation = useChatStore((s) => s.deleteConversation)
  const threads = !isAdminContext && isAuthenticated ? conversations : []
  const [pendingDelete, setPendingDelete] = React.useState<{ id: string; title: string } | null>(
    null
  )

  // Fetch once on mount / after login (never refetches on every URL change)
  React.useEffect(() => {
    if (isAdminContext || !isAuthenticated) return
    void fetchConversations()
  }, [isAdminContext, isAuthenticated, fetchConversations])

  const handleRequestDelete = (e: React.MouseEvent, thread: { id: string; title: string }) => {
    e.preventDefault()
    e.stopPropagation()
    setPendingDelete(thread)
  }

  const handleConfirmDelete = async () => {
    if (!pendingDelete) return
    const targetId = pendingDelete.id
    const isViewingDeleted = pathname === ROUTES.USER.CHAT_DETAIL(targetId)
    try {
      await deleteConversation(targetId)
      toast.success("Đã xóa đoạn chat")
      if (isViewingDeleted) {
        router.push(ROUTES.USER.CHAT)
      }
    } catch {
      toast.error("Không thể xóa đoạn chat")
    }
  }

  return (
    <aside
      className={cn(
        "flex h-full shrink-0 flex-col border-r border-border bg-surface/80 backdrop-blur-sm transition-[width] duration-300 ease-in-out",
        isCollapsed ? "w-16" : "w-64"
      )}
    >
      {isAdminContext ? (
        /* --- ADMIN MODE NAVIGATION --- */
        <div className="flex flex-1 flex-col overflow-hidden">
          {!isCollapsed && (
            <div className="px-4 pt-3 pb-1 text-2xs font-semibold tracking-wider text-muted uppercase">
              Quản trị hệ thống
            </div>
          )}
          <nav className="flex-1 space-y-1 overflow-y-auto p-2">
            {adminNavItems.map((item) => {
              const Icon = item.icon
              const isCrawlerGroup = item.href === ROUTES.ADMIN.CRAWLER
              const isActive =
                pathname === item.href ||
                (item.href !== ROUTES.ADMIN.DASHBOARD && pathname.startsWith(item.href))

              if (isCrawlerGroup && !isCollapsed) {
                return (
                  <div key={item.href} className="space-y-1">
                    <Link
                      href={item.href}
                      title={item.title}
                      aria-current={pathname === item.href ? "page" : undefined}
                      className={cn(
                        "flex items-center gap-3 rounded-lg px-3 py-2.5 text-xs font-medium transition-colors",
                        pathname === item.href
                          ? "bg-brand-primary font-semibold text-white shadow-xs"
                          : "text-body hover:bg-brand-primary-subtle hover:text-brand-primary"
                      )}
                    >
                      <Icon className="h-4 w-4 shrink-0" />
                      <span className="truncate">{item.title}</span>
                    </Link>
                    {isActive && (
                      <div className="ml-5 space-y-0.5 border-l border-border pl-3">
                        {crawlerSubnavItems.map((child) => {
                          const isChildActive =
                            pathname === child.href ||
                            (child.href !== ROUTES.ADMIN.CRAWLER &&
                              pathname.startsWith(`${child.href}/`)) ||
                            (child.href === ROUTES.ADMIN.CRAWLER_HISTORY &&
                              pathname.startsWith(`${ROUTES.ADMIN.CRAWLER}/sessions/`))

                          return (
                            <Link
                              key={child.href}
                              href={child.href}
                              aria-current={isChildActive ? "page" : undefined}
                              className={cn(
                                "block rounded-md px-3 py-2 text-xs transition-colors",
                                isChildActive
                                  ? "bg-brand-primary-subtle font-semibold text-brand-primary"
                                  : "text-muted hover:bg-brand-primary-subtle hover:text-brand-primary"
                              )}
                            >
                              {child.title}
                            </Link>
                          )
                        })}
                      </div>
                    )}
                  </div>
                )
              }

              return (
                <Link
                  key={item.href}
                  href={item.href}
                  title={item.title}
                  aria-current={isActive ? "page" : undefined}
                  className={cn(
                    "flex items-center rounded-lg transition-colors",
                    isCollapsed
                      ? "mx-auto h-10 w-10 justify-center"
                      : "gap-3 px-3 py-2.5 text-xs font-medium",
                    isActive
                      ? "bg-brand-primary font-semibold text-white shadow-xs"
                      : "text-body hover:bg-brand-primary-subtle hover:text-brand-primary"
                  )}
                >
                  <Icon className="h-4 w-4 shrink-0" />
                  {!isCollapsed && <span className="truncate">{item.title}</span>}
                </Link>
              )
            })}
          </nav>
        </div>
      ) : (
        /* --- USER MODE: CHAT SESSIONS & HISTORY --- */
        <>
          {/* New chat action */}
          <div className="border-b border-border p-3">
            {isCollapsed ? (
              <Link href={ROUTES.USER.CHAT} className="flex justify-center">
                <Button
                  size="icon"
                  title="Đoạn chat mới"
                  aria-label="Đoạn chat mới"
                  className="h-10 w-10 rounded-xl bg-brand-primary text-white shadow-xs hover:bg-brand-primary-hover"
                >
                  <Plus className="h-5 w-5" />
                </Button>
              </Link>
            ) : (
              <Link href={ROUTES.USER.CHAT}>
                <Button className="w-full justify-start gap-2 bg-brand-primary text-white shadow-xs hover:bg-brand-primary-hover">
                  <Plus className="h-4 w-4" />
                  <span>Đoạn chat mới</span>
                </Button>
              </Link>
            )}
          </div>

          {/* History list */}
          <div className="flex-1 space-y-1 overflow-y-auto p-2">
            {!isCollapsed && (
              <div className="flex items-center gap-1.5 px-2 py-1 text-xs font-semibold text-muted">
                <History className="h-3.5 w-3.5" />
                <span>Gần đây</span>
              </div>
            )}

            {threads.length === 0 && !isCollapsed && (
              <p className="px-3 py-2 text-xs text-muted">Chưa có đoạn chat nào.</p>
            )}

            {threads.map((thread) => {
              const isActive = pathname === ROUTES.USER.CHAT_DETAIL(thread.id)
              return (
                <div
                  key={thread.id}
                  className={cn(
                    "group relative flex items-center rounded-lg transition-colors",
                    isCollapsed ? "justify-center" : "",
                    isActive
                      ? "bg-brand-primary-subtle font-semibold text-brand-primary dark:text-sky-300"
                      : "text-body hover:bg-brand-primary-subtle hover:text-brand-primary dark:hover:text-sky-300"
                  )}
                >
                  <Link
                    href={ROUTES.USER.CHAT_DETAIL(thread.id)}
                    title={thread.title}
                    className={cn(
                      "flex min-w-0 flex-1 items-center",
                      isCollapsed
                        ? "mx-auto h-10 w-10 justify-center"
                        : "gap-2.5 px-3 py-2 pr-8 text-xs font-medium"
                    )}
                  >
                    <MessageSquare className="h-4 w-4 shrink-0 opacity-80" />
                    {!isCollapsed && <span className="truncate">{thread.title}</span>}
                  </Link>
                  {!isCollapsed && (
                    <button
                      type="button"
                      onClick={(e) =>
                        handleRequestDelete(e, { id: thread.id, title: thread.title })
                      }
                      title="Xóa đoạn chat"
                      aria-label={`Xóa đoạn chat ${thread.title}`}
                      className="absolute right-1.5 flex h-6 w-6 cursor-pointer items-center justify-center rounded-md text-muted transition-opacity hover:bg-destructive/10 hover:text-destructive focus-visible:opacity-100 focus-visible:ring-2 focus-visible:ring-brand-primary focus-visible:outline-none sm:opacity-0 sm:group-focus-within:opacity-100 sm:group-hover:opacity-100"
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  )}
                </div>
              )
            })}
          </div>
        </>
      )}
      <ConfirmDialog
        open={pendingDelete !== null}
        onOpenChange={(open) => {
          if (!open) setPendingDelete(null)
        }}
        title="Xóa đoạn hội thoại?"
        description={
          pendingDelete
            ? `Bạn có chắc muốn xóa đoạn chat "${pendingDelete.title}"? Thao tác này không thể hoàn tác.`
            : "Bạn có chắc muốn xóa đoạn chat này?"
        }
        confirmText="Xóa"
        cancelText="Hủy bỏ"
        variant="destructive"
        onConfirm={handleConfirmDelete}
      />
    </aside>
  )
}
