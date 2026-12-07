import { HistoryContent } from "@/features/crawler"

export default function CrawlerHistoryPage() {
  return (
    <div className="space-y-4">
      <h1 className="font-heading text-xl font-bold tracking-tight text-heading">
        Lịch sử thu thập
      </h1>
      <HistoryContent />
    </div>
  )
}
