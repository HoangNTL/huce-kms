import { SourcesContent } from "@/features/crawler"

export default function CrawlerSourcesPage() {
  return (
    <div className="space-y-4">
      <div className="space-y-1">
        <h1 className="font-heading text-xl font-bold tracking-tight text-heading">
          Nguồn và lịch thu thập
        </h1>
        <p className="text-sm text-muted-foreground">
          Cấu hình trang nguồn và lịch tự động. Kết quả được đưa vào lịch sử để kiểm tra trước khi
          lưu vào kho tài liệu.
        </p>
      </div>
      <SourcesContent />
    </div>
  )
}
