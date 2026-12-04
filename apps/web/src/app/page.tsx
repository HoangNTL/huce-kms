"use client"

import * as React from "react"
import Link from "next/link"
import Image from "next/image"
import { Button } from "@/components/ui/button"
import { UserDropdownMenu } from "@/components/layout/user-dropdown-menu"
import { ROUTES } from "@/constants/routes"
import { useAuthStore } from "@/stores/use-auth-store"
import { isUserAdmin } from "@/types/user"

const HIGHLIGHTS = [
  {
    title: "Hỏi đáp quy chế & học vụ",
    description:
      "Giải đáp nhanh quy định đào tạo, học bổng, đồ án tốt nghiệp và các thủ tục sinh viên.",
  },
  {
    title: "Trích dẫn văn bản gốc",
    description:
      "Mỗi câu trả lời đều dẫn chiếu rõ tên văn bản và số trang để tiện kiểm tra, đối chứng.",
  },
  {
    title: "Dữ liệu cập nhật từ HUCE",
    description:
      "Tổng hợp từ các quyết định, thông báo và biểu mẫu mới nhất của nhà trường.",
  },
] as const

export default function HomePage() {
  const { user, isAuthenticated, isInitialized, fetchCurrentUser } = useAuthStore()

  React.useEffect(() => {
    if (!isInitialized) {
      void fetchCurrentUser()
    }
  }, [isInitialized, fetchCurrentUser])

  const isAdmin = isAuthenticated && isUserAdmin(user?.role)

  return (
    <main className="flex min-h-screen flex-col justify-between bg-background">
      {/* Navigation Bar */}
      <header className="sticky top-0 z-30 border-b border-border bg-surface/80 backdrop-blur-sm">
        <div className="mx-auto flex h-16 max-w-6xl items-center justify-between px-4 sm:px-6">
          {/* Brand Identity with Official HUCE Logo */}
          <Link href="/" className="flex items-center gap-3 transition-opacity hover:opacity-90">
            <Image
              src="/huce-logo.svg"
              alt="HUCE Logo"
              width={36}
              height={36}
              className="h-9 w-9 shrink-0 object-contain dark:hidden"
              priority
            />
            <Image
              src="/huce-logo-dark.svg"
              alt="HUCE Logo"
              width={36}
              height={36}
              className="hidden h-9 w-9 shrink-0 object-contain dark:block"
              priority
            />
            <div className="flex flex-col text-left">
              <span className="font-heading text-base font-bold leading-tight text-heading">
                HUCE KMS
              </span>
              <span className="text-2xs leading-tight text-muted-foreground">
                Đại học Xây dựng Hà Nội
              </span>
            </div>
          </Link>

          {/* Navigation Actions */}
          <div className="flex items-center gap-2">
            {isAuthenticated && user ? (
              <UserDropdownMenu context={isAdmin ? "admin" : "user"} />
            ) : (
              <>
                <Link href={ROUTES.AUTH.LOGIN}>
                  <Button variant="ghost" size="sm" className="text-xs">
                    Đăng nhập
                  </Button>
                </Link>
                <Link href={ROUTES.AUTH.REGISTER}>
                  <Button
                    size="sm"
                    className="bg-brand-primary text-xs text-white hover:bg-brand-primary-hover"
                  >
                    Đăng ký
                  </Button>
                </Link>
              </>
            )}
          </div>
        </div>
      </header>

      {/* Hero Section */}
      <div className="mx-auto flex w-full max-w-4xl flex-1 flex-col items-center justify-center px-4 py-16 text-center sm:px-6">
        <h1 className="font-heading text-3xl font-extrabold leading-tight tracking-tight text-balance text-heading sm:text-5xl">
          Hệ thống quản trị tri thức
          <br className="hidden sm:inline" />{" "}
          và trợ lý AI <span className="text-brand-primary">HUCE</span>
        </h1>

        <p className="mt-4 max-w-2xl text-sm leading-relaxed text-muted-foreground sm:text-base">
          Tra cứu quy chế đào tạo, thủ tục học vụ và hỏi đáp cùng trợ lý AI có trích dẫn từ văn bản gốc của Đại học Xây dựng Hà Nội.
        </p>

        {/* Action Buttons */}
        <div className="mt-7 flex flex-wrap items-center justify-center gap-3">
          <Link href={ROUTES.USER.CHAT}>
            <Button
              size="lg"
              className="bg-brand-primary px-6 font-semibold text-white shadow-xs hover:bg-brand-primary-hover"
            >
              Trò chuyện với AI
            </Button>
          </Link>
          {isAdmin && (
            <Link href={ROUTES.ADMIN.DASHBOARD}>
              <Button size="lg" variant="outline" className="border-border px-6 font-medium">
                Trang quản trị
              </Button>
            </Link>
          )}
        </div>

        {/* Clean 3-column Value Strip */}
        <div className="mt-16 grid w-full grid-cols-1 gap-6 border-t border-border/70 pt-8 text-left sm:grid-cols-3 sm:gap-0 sm:divide-x sm:divide-border/70">
          {HIGHLIGHTS.map((item, idx) => (
            <div
              key={item.title}
              className={
                idx === 0
                  ? "sm:pr-6"
                  : idx === HIGHLIGHTS.length - 1
                    ? "sm:pl-6"
                    : "sm:px-6"
              }
            >
              <h2 className="font-heading text-sm font-semibold text-heading">
                {item.title}
              </h2>
              <p className="mt-1.5 text-xs leading-relaxed text-muted-foreground">
                {item.description}
              </p>
            </div>
          ))}
        </div>
      </div>

      {/* Footer */}
      <footer className="border-t border-border bg-surface py-6 text-center text-xs text-muted-foreground">
        <p>© {new Date().getFullYear()} Trường Đại học Xây dựng Hà Nội (HUCE)</p>
      </footer>
    </main>
  )
}
