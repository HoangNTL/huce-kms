"use client"

import * as React from "react"
import {
  Search,
  RotateCcw,
  User as UserIcon,
  AlertCircle,
} from "lucide-react"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Card, CardContent } from "@/components/ui/card"
import {
  Table,
  TableHeader,
  TableBody,
  TableRow,
  TableHead,
  TableCell,
} from "@/components/ui/table"
import {
  Select,
  SelectTrigger,
  SelectValue,
  SelectContent,
  SelectItem,
} from "@/components/ui/select"
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogDescription,
  DialogFooter,
} from "@/components/ui/dialog"
import {
  Tooltip,
  TooltipContent,
  TooltipProvider,
  TooltipTrigger,
} from "@/components/ui/tooltip"
import { DataTablePagination } from "@/components/shared/data-table-pagination"
import { TableSkeleton } from "@/components/shared/table-skeleton"
import { Empty, EmptyHeader, EmptyTitle, EmptyMedia } from "@/components/ui/empty"
import { toast } from "@/components/ui/sonner"
import { userService } from "@/features/users/services/user-service"
import { useAuthStore } from "@/stores/use-auth-store"
import { UserRole, ROLE_LABELS, isUserAdmin, type UserProfile } from "@/types/user"

const ROLE_OPTIONS: Record<string, string> = {
  ALL: "Tất cả vai trò",
  ADMIN: ROLE_LABELS[UserRole.ADMIN],
  USER: ROLE_LABELS[UserRole.USER],
}

const STATUS_OPTIONS: Record<string, string> = {
  ALL: "Tất cả trạng thái",
  ACTIVE: "Hoạt động",
  LOCKED: "Đã khóa",
}

export default function AdminUsersPage() {
  const currentUser = useAuthStore((s) => s.user)
  const [users, setUsers] = React.useState<UserProfile[]>([])
  const [isLoading, setIsLoading] = React.useState(true)
  const [searchTerm, setSearchTerm] = React.useState("")
  const [roleFilter, setRoleFilter] = React.useState<string>("ALL")
  const [statusFilter, setStatusFilter] = React.useState<string>("ALL")
  const [currentPage, setCurrentPage] = React.useState(1)
  const [pageSize, setPageSize] = React.useState(10)
  const [totalItems, setTotalItems] = React.useState(0)
  const [refreshKey, setRefreshKey] = React.useState(0)

  // Dialog States
  const [toggleTarget, setToggleTarget] = React.useState<UserProfile | null>(null)
  const [isUpdatingStatus, setIsUpdatingStatus] = React.useState(false)

  React.useEffect(() => {
    let ignore = false
    userService
      .getUsers({
        page: currentPage,
        pageSize,
        search: searchTerm.trim() || undefined,
        role: roleFilter !== "ALL" ? roleFilter.toLowerCase() : undefined,
        is_active: statusFilter === "ACTIVE" ? true : statusFilter === "LOCKED" ? false : undefined,
      })
      .then((res) => {
        if (!ignore) {
          const mapped: UserProfile[] = (res.items || []).map((u) => ({
            ...u,
            id: String(u.id),
            full_name: u.full_name || u.username,
            role: isUserAdmin(u.role) ? UserRole.ADMIN : UserRole.USER,
            is_active: u.is_active ?? true,
          }))
          setUsers(mapped)
          setTotalItems(res.total ?? mapped.length)
          setIsLoading(false)
        }
      })
      .catch((err) => {
        if (!ignore) {
          toast.error("Không thể tải danh sách tài khoản", {
            description: err instanceof Error ? err.message : "Lỗi kết nối máy chủ.",
          })
          setIsLoading(false)
        }
      })
    return () => {
      ignore = true
    }
  }, [currentPage, pageSize, searchTerm, roleFilter, statusFilter, refreshKey])

  const handleConfirmToggleStatus = async () => {
    if (!toggleTarget) return
    setIsUpdatingStatus(true)
    const currentActive = toggleTarget.is_active ?? true
    try {
      await userService.updateStatus(toggleTarget.id, { is_active: !currentActive })
      toast.success(
        !currentActive
          ? `Đã mở khóa tài khoản "${toggleTarget.username}" thành công`
          : `Đã khóa tài khoản "${toggleTarget.username}" thành công`
      )
      setToggleTarget(null)
      setRefreshKey((k) => k + 1)
    } catch (err) {
      toast.error("Cập nhật trạng thái tài khoản thất bại", {
        description: err instanceof Error ? err.message : "Lỗi kết nối máy chủ.",
      })
    } finally {
      setIsUpdatingStatus(false)
    }
  }

  const hasActiveFilters = searchTerm !== "" || roleFilter !== "ALL" || statusFilter !== "ALL"

  return (
    <div className="space-y-6">
      {/* Page Title: Clean & Focused */}
      <div>
        <h1 className="font-heading text-xl font-bold tracking-tight text-heading">
          Quản lý tài khoản
        </h1>
      </div>

      <Card className="rounded-xl border border-slate-200/80 bg-surface shadow-xs py-0 gap-0">
        <div className="p-4 border-b border-border/50">
          <div className="flex flex-col gap-3 lg:flex-row lg:items-center lg:justify-between">
            {/* Search Input with perfect vertical centering */}
            <div className="relative w-full sm:w-80">
              <Search className="pointer-events-none absolute top-1/2 left-3 h-3.5 w-3.5 -translate-y-1/2 text-muted" />
              <Input
                placeholder="Tìm theo họ tên, email, tên đăng nhập..."
                value={searchTerm}
                onChange={(e) => {
                  setSearchTerm(e.target.value)
                  setCurrentPage(1)
                }}
                className="pl-9 text-xs rounded-lg"
              />
            </div>

            {/* Filter toolbar */}
            <div className="flex flex-wrap items-center gap-2">
              <Select
                items={ROLE_OPTIONS}
                value={roleFilter}
                onValueChange={(val) => {
                  setRoleFilter(val ?? "ALL")
                  setCurrentPage(1)
                }}
              >
                <SelectTrigger className="h-8 min-w-36 rounded-lg text-xs">
                  <SelectValue placeholder="Tất cả vai trò">
                    {(val) => ROLE_OPTIONS[String(val)] || "Tất cả vai trò"}
                  </SelectValue>
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="ALL">Tất cả vai trò</SelectItem>
                  <SelectItem value="ADMIN">Quản trị viên</SelectItem>
                  <SelectItem value="USER">Người dùng</SelectItem>
                </SelectContent>
              </Select>

              <Select
                items={STATUS_OPTIONS}
                value={statusFilter}
                onValueChange={(val) => {
                  setStatusFilter(val ?? "ALL")
                  setCurrentPage(1)
                }}
              >
                <SelectTrigger className="h-8 min-w-36 rounded-lg text-xs">
                  <SelectValue placeholder="Tất cả trạng thái">
                    {(val) => STATUS_OPTIONS[String(val)] || "Tất cả trạng thái"}
                  </SelectValue>
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="ALL">Tất cả trạng thái</SelectItem>
                  <SelectItem value="ACTIVE">Hoạt động</SelectItem>
                  <SelectItem value="LOCKED">Đã khóa</SelectItem>
                </SelectContent>
              </Select>

              {hasActiveFilters && (
                <Button
                  variant="ghost"
                  size="sm"
                  onClick={() => {
                    setSearchTerm("")
                    setRoleFilter("ALL")
                    setStatusFilter("ALL")
                    setCurrentPage(1)
                  }}
                  className="h-8 gap-1 rounded-lg text-xs text-muted hover:text-heading"
                >
                  <RotateCcw className="h-3 w-3" />
                  <span>Đặt lại</span>
                </Button>
              )}
            </div>
          </div>
        </div>

        <CardContent className="p-0">
          <div className="overflow-x-auto">
            <Table>
              <TableHeader>
                <TableRow className="border-b border-border/60 bg-muted/40 hover:bg-muted/40">
                  <TableHead className="w-14 text-center text-2xs font-semibold uppercase tracking-wider text-slate-400">
                    STT
                  </TableHead>
                  <TableHead className="text-2xs font-semibold uppercase tracking-wider text-slate-400">
                    Họ và tên
                  </TableHead>
                  <TableHead className="text-2xs font-semibold uppercase tracking-wider text-slate-400">
                    Tên đăng nhập
                  </TableHead>
                  <TableHead className="text-2xs font-semibold uppercase tracking-wider text-slate-400">
                    Email
                  </TableHead>
                  <TableHead className="text-2xs font-semibold uppercase tracking-wider text-slate-400">
                    Vai trò
                  </TableHead>
                  <TableHead className="text-2xs font-semibold uppercase tracking-wider text-slate-400">
                    Trạng thái
                  </TableHead>
                  <TableHead className="text-right text-2xs font-semibold uppercase tracking-wider text-slate-400 pr-5">
                    Thao tác
                  </TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {isLoading ? (
                  <TableSkeleton columns={7} rows={5} />
                ) : users.length === 0 ? (
                  <TableRow>
                    <TableCell colSpan={7} className="py-10 text-center">
                      <Empty className="border-0 p-0">
                        <EmptyMedia variant="icon" className="h-10 w-10 rounded-full bg-slate-100 text-slate-400">
                          <UserIcon className="h-5 w-5" />
                        </EmptyMedia>
                        <EmptyHeader>
                          <EmptyTitle className="text-sm font-medium text-slate-600">
                            {hasActiveFilters
                              ? "Không tìm thấy tài khoản phù hợp"
                              : "Chưa có tài khoản người dùng"}
                          </EmptyTitle>
                        </EmptyHeader>
                      </Empty>
                    </TableCell>
                  </TableRow>
                ) : (
                  users.map((user, idx) => {
                    const stt = (currentPage - 1) * pageSize + idx + 1
                    const isAdmin = isUserAdmin(user.role)
                    const isActive = user.is_active ?? true
                    const isSelf = currentUser != null && String(currentUser.id) === String(user.id)
                    const fullName = user.full_name || user.username

                    return (
                      <TableRow
                        key={String(user.id)}
                        className="transition-colors hover:bg-muted/50"
                      >
                        {/* Column STT */}
                        <TableCell className="w-14 text-center text-xs font-medium text-muted-foreground">
                          {stt}
                        </TableCell>

                        {/* Column Họ và tên */}
                        <TableCell className="text-xs font-semibold text-heading">
                          {fullName}
                        </TableCell>

                        {/* Column Tên đăng nhập */}
                        <TableCell className="text-xs font-medium text-body">
                          {user.username}
                        </TableCell>

                        {/* Column Email */}
                        <TableCell className="text-xs font-normal text-muted-foreground">
                          {user.email}
                        </TableCell>

                        {/* Column Vai trò */}
                        <TableCell>
                          {isAdmin ? (
                            <span className="inline-flex items-center rounded-md border border-brand-primary/20 bg-brand-primary/8 px-2 py-0.5 text-xs font-medium text-brand-primary dark:border-sky-400/30 dark:bg-sky-400/10 dark:text-sky-400">
                              Quản trị viên
                            </span>
                          ) : (
                            <span className="inline-flex items-center rounded-md border border-border bg-muted/40 px-2 py-0.5 text-xs font-medium text-muted-foreground">
                              Người dùng
                            </span>
                          )}
                        </TableCell>

                        {/* Column Trạng thái */}
                        <TableCell>
                          {isActive ? (
                            <span className="inline-flex items-center gap-1.5 text-xs font-medium text-emerald-700 dark:text-emerald-400">
                              <span className="h-1.5 w-1.5 rounded-full bg-emerald-500" />
                              Hoạt động
                            </span>
                          ) : (
                            <span className="inline-flex items-center gap-1.5 text-xs font-medium text-rose-700 dark:text-rose-400">
                              <span className="h-1.5 w-1.5 rounded-full bg-rose-500" />
                              Đã khóa
                            </span>
                          )}
                        </TableCell>

                        {/* Column Thao tác */}
                        <TableCell className="text-right pr-5">
                          {isSelf ? (
                            <TooltipProvider>
                              <Tooltip>
                                <TooltipTrigger
                                  render={<span className="inline-block cursor-not-allowed" />}
                                >
                                  <Button
                                    variant="ghost"
                                    size="sm"
                                    disabled
                                    className="h-7 rounded-md px-2.5 text-xs font-medium text-rose-600 disabled:opacity-40 dark:text-rose-400"
                                  >
                                    Khóa
                                  </Button>
                                </TooltipTrigger>
                                <TooltipContent side="left">
                                  Không thể tự khóa tài khoản đang đăng nhập
                                </TooltipContent>
                              </Tooltip>
                            </TooltipProvider>
                          ) : (
                            <Button
                              variant="ghost"
                              size="sm"
                              onClick={() => setToggleTarget(user)}
                              className={`h-7 rounded-md px-2.5 text-xs font-medium transition-colors ${
                                isActive
                                  ? "text-rose-600 hover:bg-rose-50 hover:text-rose-700 dark:text-rose-400 dark:hover:bg-rose-950/50 dark:hover:text-rose-300"
                                  : "text-emerald-700 hover:bg-emerald-50 hover:text-emerald-800 dark:text-emerald-400 dark:hover:bg-emerald-950/50 dark:hover:text-emerald-300"
                              }`}
                            >
                              {isActive ? "Khóa" : "Mở khóa"}
                            </Button>
                          )}
                        </TableCell>
                      </TableRow>
                    )
                  })
                )}
              </TableBody>
            </Table>
          </div>

          {/* Table Footer with Pagination & Result Count */}
          <DataTablePagination
            currentPage={currentPage}
            pageSize={pageSize}
            totalItems={totalItems}
            onPageChange={setCurrentPage}
            onPageSizeChange={(newSize) => {
              setPageSize(newSize)
              setCurrentPage(1)
            }}
            pageSizeOptions={[5, 10, 20]}
          />
        </CardContent>
      </Card>


      {/* Lock/Unlock Confirmation Dialog */}
      <Dialog open={!!toggleTarget} onOpenChange={(open) => !open && setToggleTarget(null)}>
        <DialogContent className="sm:max-w-md rounded-2xl">
          <DialogHeader>
            <div className="flex items-center gap-2">
              <AlertCircle
                className={`h-5 w-5 ${
                  toggleTarget?.is_active ? "text-rose-600" : "text-emerald-600"
                }`}
              />
              <DialogTitle className="font-heading text-lg font-bold text-heading">
                {toggleTarget?.is_active ? "Khóa tài khoản" : "Mở khóa tài khoản"}
              </DialogTitle>
            </div>
            <DialogDescription className="text-xs text-muted pt-1">
              {toggleTarget?.is_active ? (
                <>
                  Tài khoản{" "}
                  <strong className="text-heading">&ldquo;{toggleTarget?.username}&rdquo;</strong> sẽ
                  không thể đăng nhập vào hệ thống.
                </>
              ) : (
                <>
                  Tài khoản{" "}
                  <strong className="text-heading">&ldquo;{toggleTarget?.username}&rdquo;</strong> sẽ
                  được phép đăng nhập trở lại.
                </>
              )}
            </DialogDescription>
          </DialogHeader>
          <DialogFooter className="gap-2 sm:gap-2">
            <Button
              variant="outline"
              size="sm"
              onClick={() => setToggleTarget(null)}
              disabled={isUpdatingStatus}
              className="rounded-lg text-xs"
            >
              Hủy
            </Button>
            <Button
              size="sm"
              onClick={handleConfirmToggleStatus}
              loading={isUpdatingStatus}
              loadingText="Đang xử lý..."
              className={`rounded-lg text-xs font-medium text-white shadow-xs ${
                toggleTarget?.is_active
                  ? "bg-rose-600 hover:bg-rose-700"
                  : "bg-emerald-600 hover:bg-emerald-700"
              }`}
            >
              Xác nhận
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  )
}
