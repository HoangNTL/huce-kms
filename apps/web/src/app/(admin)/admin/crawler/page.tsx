"use client"

import * as React from "react"
import { useRouter } from "next/navigation"
import { toast } from "@/components/ui/sonner"
import { CollectionContent, crawlerService } from "@/features/crawler"
import { categoryService, type CategoryItem } from "@/features/categories"
import { ROUTES } from "@/constants/routes"

export default function AdminCrawlerPage() {
  const router = useRouter()
  const [categories, setCategories] = React.useState<CategoryItem[]>([])
  const [queueCount, setQueueCount] = React.useState<number>(0)

  const loadQueueCount = React.useCallback(async () => {
    const queue = await crawlerService.getQueue()
    return queue?.approved_total ?? queue?.approved_urls?.length ?? 0
  }, [])

  const handleCollectionCompleted = React.useCallback(() => {
    router.push(ROUTES.ADMIN.CRAWLER_HISTORY)
  }, [router])

  React.useEffect(() => {
    let cancelled = false
    categoryService
      .getCategories()
      .then((data) => {
        if (!cancelled) setCategories(data || [])
      })
      .catch((error: unknown) => {
        if (!cancelled) {
          toast.error("Không thể tải danh mục tài liệu", {
            description: error instanceof Error ? error.message : "Vui lòng thử lại.",
          })
        }
      })
    return () => {
      cancelled = true
    }
  }, [])

  React.useEffect(() => {
    let cancelled = false
    loadQueueCount()
      .then((count) => {
        if (!cancelled) {
          setQueueCount(count)
        }
      })
      .catch((error: unknown) => {
        if (!cancelled) {
          toast.error("Không thể tải số URL trong hàng đợi", {
            description: error instanceof Error ? error.message : "Vui lòng thử lại.",
          })
        }
      })
    return () => {
      cancelled = true
    }
  }, [loadQueueCount])

  return (
    <div className="space-y-4">
      <h1 className="font-heading text-xl font-bold tracking-tight text-heading">
        Thu thập dữ liệu
      </h1>
      <CollectionContent
        categories={categories}
        approvedQueueCount={queueCount}
        onQueueCountChange={setQueueCount}
        onCompleted={handleCollectionCompleted}
      />
    </div>
  )
}
