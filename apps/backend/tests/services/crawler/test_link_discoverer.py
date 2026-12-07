import unittest

from bs4 import BeautifulSoup

from api.services.crawler.core.link_discoverer import LinkDiscoverer

HTML_WITH_MEDIA = """
<div class="content">
    <p>Quyết định kèm theo:</p>
    <a href="/files/quyet-dinh.pdf">Tải về Quyết định</a>
    <a href="https://ctsv.huce.edu.vn/docs/phu-luc.PDF">Phụ lục</a>
    <a href="/tin-tuc">Xem tin khác</a>
    <img src="/images/so-do.png" alt="Sơ đồ quy trình" width="600" height="400" />
    <img src="/icons/icon-arrow.svg" alt="icon" width="16" height="16" />
    <img src="data:image/png;base64,iVBORw0KGgoAAA..." alt="tracking" />
</div>
"""


class TestLinkDiscoverer(unittest.TestCase):
    def test_discover_pdfs_and_images(self):
        soup = BeautifulSoup(HTML_WITH_MEDIA, "lxml")
        base_url = "https://ctsv.huce.edu.vn/thong-bao-1"
        discovered = LinkDiscoverer.discover(soup, base_url)

        # Should discover 2 PDFs, resolved to absolute URLs
        pdf_urls = [p.url for p in discovered.pdfs]
        self.assertEqual(len(pdf_urls), 2)
        self.assertIn("https://ctsv.huce.edu.vn/files/quyet-dinh.pdf", pdf_urls)
        self.assertIn("https://ctsv.huce.edu.vn/docs/phu-luc.PDF", pdf_urls)

        # Should discover genuine content image, filtering out icons and base64
        image_urls = [img.url for img in discovered.images]
        self.assertEqual(len(image_urls), 1)
        self.assertIn("https://ctsv.huce.edu.vn/images/so-do.png", image_urls)

    def test_discover_office_attachments(self):
        html = """
        <div class="content">
            <a href="/bieu-mau/don-bao-luu.docx">Mẫu đơn bảo lưu</a>
            <a href="/hoc-phi/bang-muc-thu-2026.xlsx">Bảng học phí</a>
        </div>
        """
        discovered = LinkDiscoverer.discover(BeautifulSoup(html, "lxml"), "https://daotao.huce.edu.vn/tb")
        urls = [p.url for p in discovered.pdfs]
        self.assertIn("https://daotao.huce.edu.vn/bieu-mau/don-bao-luu.docx", urls)
        self.assertIn("https://daotao.huce.edu.vn/hoc-phi/bang-muc-thu-2026.xlsx", urls)

    def test_normalizes_windows_separators_in_image_url(self):
        html = (
            r'<div><img src="https://media.huce.edu.vn/Media\2_SINHVIEN\FolderFunc'
            r'\202612\Images\notice.jpg" /></div>'
        )
        discovered = LinkDiscoverer.discover(
            BeautifulSoup(html, "lxml"),
            "https://sinhvien.huce.edu.vn/news",
        )

        self.assertEqual(
            [image.url for image in discovered.images],
            ["https://media.huce.edu.vn/Media/2_SINHVIEN/FolderFunc/202612/Images/notice.jpg"],
        )

    def test_discovers_attachment_with_download_query_and_filename_in_link_text(self):
        html = """
        <div class="news-download-file">
            <a href="/news/thong-bao.html?download=1&id=0">
                Tập tin 1: quyet-dinh_dot-2.pdf
            </a>
            <a href="#" title="not-a-file.pdf">Mở tài liệu</a>
            <a href="https://drive.google.com/file/d/example/view" title="drive-file.pdf">
                Tải PDF từ Drive
            </a>
        </div>
        """
        soup = BeautifulSoup(html, "lxml")

        discovered = LinkDiscoverer.discover(
            soup,
            "https://bomoncau.huce.edu.vn/vi/news/thong-bao.html",
        )

        self.assertEqual(len(discovered.pdfs), 2)
        self.assertEqual(
            discovered.pdfs[0].url,
            "https://bomoncau.huce.edu.vn/news/thong-bao.html?download=1&id=0",
        )
        self.assertEqual(discovered.pdfs[0].title, "quyet-dinh_dot-2.pdf")
        self.assertEqual(
            discovered.pdfs[1].url,
            "https://drive.google.com/uc?export=download&id=example",
        )
        self.assertEqual(
            soup.select_one("a[href*='download=1']")["href"],
            discovered.pdfs[0].url,
        )

    def test_duplicate_relative_pdf_and_image_links_are_all_rewritten_to_absolute(self):
        html = """
        <div class="content">
            <a href="/files/dup.pdf">Tải lần 1</a>
            <a href="/files/dup.pdf">Tải lần 2</a>
            <img src="/images/chart.png" width="400" height="300" />
            <img src="/images/chart.png" width="400" height="300" />
        </div>
        """
        soup = BeautifulSoup(html, "lxml")
        discovered = LinkDiscoverer.discover(soup, "https://ctsv.huce.edu.vn/thong-bao")

        self.assertEqual(len(discovered.pdfs), 1)
        self.assertEqual(len(discovered.images), 1)
        self.assertEqual(
            [a["href"] for a in soup.find_all("a")],
            [
                "https://ctsv.huce.edu.vn/files/dup.pdf",
                "https://ctsv.huce.edu.vn/files/dup.pdf",
            ],
        )
        self.assertEqual(
            [img["src"] for img in soup.find_all("img")],
            [
                "https://ctsv.huce.edu.vn/images/chart.png",
                "https://ctsv.huce.edu.vn/images/chart.png",
            ],
        )
