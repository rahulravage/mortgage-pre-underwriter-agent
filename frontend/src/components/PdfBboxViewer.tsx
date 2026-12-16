import { useEffect, useRef, useState } from "react";
import * as pdfjsLib from "pdfjs-dist";
import type { PDFDocumentProxy } from "pdfjs-dist";

pdfjsLib.GlobalWorkerOptions.workerSrc = new URL(
  "pdfjs-dist/build/pdf.worker.min.mjs",
  import.meta.url
).toString();

export interface BboxHighlight {
  x0: number;
  y0: number;
  x1: number;
  y1: number;
  label?: string;
  amber?: boolean;
}

interface PdfBboxViewerProps {
  pdfUrl: string | null;
  filename: string | null;
  pageNum: number;
  highlight: BboxHighlight | null;
  onPageChange?: (page: number) => void;
}

export default function PdfBboxViewer({
  pdfUrl,
  filename,
  pageNum,
  highlight,
  onPageChange,
}: PdfBboxViewerProps) {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const containerRef = useRef<HTMLDivElement | null>(null);
  const [pdfDoc, setPdfDoc] = useState<PDFDocumentProxy | null>(null);
  const [totalPages, setTotalPages] = useState<number>(1);
  const [scale, setScale] = useState<number>(1.25);
  const [viewportSize, setViewportSize] = useState<{ width: number; height: number }>({
    width: 0,
    height: 0,
  });
  const [loading, setLoading] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!pdfUrl) {
      setPdfDoc(null);
      setTotalPages(1);
      setError(null);
      return;
    }

    let cancelled = false;
    setLoading(true);
    setError(null);

    const loadingTask = pdfjsLib.getDocument(pdfUrl);
    loadingTask.promise
      .then((doc) => {
        if (cancelled) {
          doc.destroy();
          return;
        }
        setPdfDoc(doc);
        setTotalPages(doc.numPages);
        setLoading(false);
      })
      .catch((err) => {
        if (!cancelled) {
          setError(`Failed to load PDF: ${err instanceof Error ? err.message : String(err)}`);
          setLoading(false);
        }
      });

    return () => {
      cancelled = true;
      loadingTask.destroy();
    };
  }, [pdfUrl]);

  useEffect(() => {
    if (!pdfDoc || !canvasRef.current) return;
    let cancelled = false;
    const clampedPage = Math.max(1, Math.min(pageNum || 1, pdfDoc.numPages));

    pdfDoc
      .getPage(clampedPage)
      .then((page) => {
        if (cancelled || !canvasRef.current) return;
        const viewport = page.getViewport({ scale });
        const canvas = canvasRef.current;
        const ctx = canvas.getContext("2d");
        if (!ctx) return;

        canvas.width = viewport.width;
        canvas.height = viewport.height;
        setViewportSize({ width: viewport.width, height: viewport.height });

        const renderTask = page.render({ canvasContext: ctx, viewport });
        renderTask.promise
          .then(() => {
            if (!cancelled && highlight && containerRef.current) {
              const targetTop = Math.max(0, highlight.y0 * viewport.height - 120);
              containerRef.current.scrollTo({ top: targetTop, behavior: "smooth" });
            }
          })
          .catch(() => {
            // ignore cancelled render
          });
      })
      .catch((err) => {
        if (!cancelled) {
          setError(`Page render failed: ${err instanceof Error ? err.message : String(err)}`);
        }
      });

    return () => {
      cancelled = true;
    };
  }, [pdfDoc, pageNum, scale, highlight]);

  const currentPage = Math.max(1, Math.min(pageNum || 1, totalPages));

  const overlayStyle =
    highlight && viewportSize.width > 0 && viewportSize.height > 0
      ? {
          left: `${highlight.x0 * viewportSize.width}px`,
          top: `${highlight.y0 * viewportSize.height}px`,
          width: `${Math.max(16, (highlight.x1 - highlight.x0) * viewportSize.width)}px`,
          height: `${Math.max(14, (highlight.y1 - highlight.y0) * viewportSize.height)}px`,
        }
      : null;

  return (
    <div className="pdf-pane">
      <div className="pdf-toolbar">
        <div className="pdf-doc-title">
          {filename ? <span className="mono-inline">{filename}</span> : "Select a document or finding"}
        </div>
        <div className="pdf-controls">
          <button
            className="btn-secondary btn-xs"
            disabled={currentPage <= 1 || !pdfDoc}
            onClick={() => onPageChange?.(currentPage - 1)}
          >
            Prev
          </button>
          <span className="mono-inline">
            Page {currentPage} / {totalPages}
          </span>
          <button
            className="btn-secondary btn-xs"
            disabled={currentPage >= totalPages || !pdfDoc}
            onClick={() => onPageChange?.(currentPage + 1)}
          >
            Next
          </button>
          <button
            className="btn-secondary btn-xs"
            onClick={() => setScale((s) => Math.max(0.75, +(s - 0.15).toFixed(2)))}
          >
            −
          </button>
          <span className="mono-inline">{Math.round(scale * 100)}%</span>
          <button
            className="btn-secondary btn-xs"
            onClick={() => setScale((s) => Math.min(2.2, +(s + 0.15).toFixed(2)))}
          >
            +
          </button>
        </div>
      </div>

      <div className="pdf-scroll-area" ref={containerRef}>
        {!pdfUrl && (
          <div className="empty-state">
            Click any extracted finding on the left to jump directly to its exact PDF page and
            highlighted bounding box.
          </div>
        )}
        {loading && <div className="empty-state small">Rendering PDF via PDF.js...</div>}
        {error && <div className="alert-strip alert-amber">{error}</div>}
        {pdfUrl && (
          <div
            className="pdf-canvas-wrap"
            style={{
              width: viewportSize.width || "auto",
              height: viewportSize.height || "auto",
            }}
          >
            <canvas ref={canvasRef} className="pdf-canvas" />
            {overlayStyle && (
              <div
                className={`bbox-overlay ${highlight?.amber ? "bbox-overlay-amber" : "bbox-overlay-blue"}`}
                style={overlayStyle}
              >
                {highlight?.label && <span className="bbox-tag">{highlight.label}</span>}
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
