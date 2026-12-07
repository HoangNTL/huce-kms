"use client"

import * as React from "react"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import type { CategoryItem } from "@/features/categories"
import { DirectCrawlTab } from "./direct-crawl-tab"
import { DiscoveryTab } from "./discovery-tab"
import { QueueTab } from "./queue-tab"

interface CollectionContentProps {
  categories: CategoryItem[]
  approvedQueueCount: number
  onQueueCountChange: (count: number) => void
  onCompleted: () => void
}

type CollectionMode = "single" | "list"

export function CollectionContent({
  categories,
  approvedQueueCount,
  onQueueCountChange,
  onCompleted,
}: CollectionContentProps) {
  const [mode, setMode] = React.useState<CollectionMode>("single")
  const [showQueue, setShowQueue] = React.useState(false)

  const openQueue = () => {
    setMode("list")
    setShowQueue(true)
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div
          role="group"
          aria-label="Cách thu thập"
          className="inline-flex rounded-lg border border-border bg-muted/40 p-1"
        >
          <Button
            type="button"
            size="sm"
            variant={mode === "single" ? "default" : "ghost"}
            aria-pressed={mode === "single"}
            onClick={() => {
              setMode("single")
              setShowQueue(false)
            }}
            className="h-8 px-3 text-xs"
          >
            Một URL
          </Button>
          <Button
            type="button"
            size="sm"
            variant={mode === "list" ? "default" : "ghost"}
            aria-pressed={mode === "list"}
            onClick={() => {
              setMode("list")
              setShowQueue(false)
            }}
            className="h-8 px-3 text-xs"
          >
            Tìm bài viết
          </Button>
        </div>

        {mode === "single" && approvedQueueCount > 0 && (
          <Button
            type="button"
            size="sm"
            variant="outline"
            onClick={openQueue}
            className="h-8 gap-2 text-xs"
          >
            Xem URL đã duyệt
            <Badge variant="secondary" className="h-5 min-w-5 px-1.5 text-2xs">
              {approvedQueueCount}
            </Badge>
          </Button>
        )}
      </div>

      {mode === "single" ? (
        <DirectCrawlTab categories={categories} />
      ) : (
        <>
          <ol
            aria-label="Các bước thu thập từ trang danh sách"
            className="flex items-center gap-2 text-xs"
          >
            <li>
              <Button
                type="button"
                size="sm"
                variant={showQueue ? "ghost" : "secondary"}
                onClick={() => setShowQueue(false)}
                className="h-8 px-3"
              >
                1. Khám phá liên kết
              </Button>
            </li>
            <li aria-hidden="true" className="text-muted-foreground">
              ›
            </li>
            <li>
              <Button
                type="button"
                size="sm"
                variant={showQueue ? "secondary" : "ghost"}
                onClick={openQueue}
                disabled={approvedQueueCount === 0 && !showQueue}
                className="h-8 gap-2 px-3"
              >
                2. Kiểm tra và thu thập
              </Button>
            </li>
          </ol>

          {showQueue ? (
            <QueueTab
              categories={categories}
              onQueueCountChange={onQueueCountChange}
              onCompleted={onCompleted}
            />
          ) : (
            <DiscoveryTab
              onApproved={() => {
                setShowQueue(true)
              }}
            />
          )}
        </>
      )}
    </div>
  )
}
