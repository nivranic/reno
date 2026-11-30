/** Search: IME-safe input, debounced as-you-type + immediate Enter, URL-held
 * filters, token highlighting via <mark> (no raw HTML), ms-precise deep links.
 * v2: multi-axis filters (工种/空间/阶段/知识维度) + dimension/nature tags. */
import { useDeferredValue, useEffect, useMemo, useState } from "react";
import { useSearchParams } from "react-router";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Search as SearchIcon } from "lucide-react";
import { facetsQuery, qk, searchQuery } from "@/lib/queries";
import type { SearchResponse, SearchRow } from "@/lib/api-types";
import { fmtMs, videoEvidencePath } from "@/lib/time";
import { useScrollRestore } from "@/lib/url-state";
import { PageHeader, EmptyState, ErrorState, ListSkeleton, InlineSpinner } from "@/components/shared/states";
import { PolarityBadge } from "@/components/shared/status-badge";
import { DimensionBadge, NatureBadge } from "@/components/shared/knowledge-tags";
import { ModalityTag } from "@/components/shared/modality-tag";
import { Input, Select } from "@/components/ui/field";
import { Button } from "@/components/ui/button";
import { EvidenceLink } from "@/components/shared/evidence-link";
import { KnowledgeDetails } from "@/components/shared/knowledge-details";

export default function SearchPage() {
  const client = useQueryClient();
  const [params, setParams] = useSearchParams();
  const q = params.get("q") ?? "";
  const category = params.get("category") ?? "";
  const space = params.get("space") ?? "";
  const stage = params.get("stage") ?? "";
  const dimension = params.get("dimension") ?? "";
  const page = Math.max(1, Number(params.get("page")) || 1);
  const pageSize = Math.min(100, Math.max(1, Number(params.get("page_size")) || 30));
  const filters = useMemo(
    () => ({ category, space, stage, dimension, page: String(page), page_size: String(pageSize) }),
    [category, space, stage, dimension, page, pageSize],
  );

  // local input state; committed to URL (which drives the query) debounced or on submit
  const [input, setInput] = useState(q);
  const [composing, setComposing] = useState(false);
  const deferredInput = useDeferredValue(input);

  useEffect(() => {
    if (composing) return; // mid-IME: never commit a half-composed string
    if (deferredInput === q) return;
    const timer = window.setTimeout(() => {
      setParams(
        (prev) => {
          const next = new URLSearchParams(prev);
          if (deferredInput.trim()) next.set("q", deferredInput.trim());
          else next.delete("q");
          next.delete("page");
          return next;
        },
        { replace: true },
      );
    }, 350);
    return () => window.clearTimeout(timer);
  }, [deferredInput, q, composing, setParams]);

  useEffect(() => setInput(q), [q]); // back/forward sync

  const facets = useQuery(facetsQuery);
  const results = useQuery(searchQuery(q, filters));
  const firstPage = client.getQueryData<SearchResponse>(qk.search(q, { ...filters, page: "1" }));
  const changedDuringPaging = page > 1 && firstPage?.kb_revision != null && results.data?.kb_revision != null
    && firstPage.kb_revision !== results.data.kb_revision;
  // §4.2: a list page must not pop the soft keyboard on arrival — autofocus
  // is a desktop-only affordance; phones enter via explicit tap
  const [autoFocus] = useState(
    () => typeof window !== "undefined" && window.matchMedia("(min-width: 768px)").matches,
  );
  const scroll = useScrollRestore(`search:${q}:${category}:${space}:${stage}:${dimension}:${page}:${pageSize}`);
  useEffect(() => {
    scroll.restore();
    return scroll.save;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [q, category, space, stage, dimension, page, pageSize]);

  const setParam = (key: string, v: string) =>
    setParams(
      (prev) => {
        const next = new URLSearchParams(prev);
        if (v) next.set(key, v);
        else next.delete(key);
        if (key !== "page") next.delete("page");
        return next;
      },
      { replace: true },
    );

  const tokens = useMemo(
    () =>
      [q.trim(), ...q.trim().split(/\s+/).filter((t) => t.length > 1)].filter(
        Boolean,
      ),
    [q],
  );

  return (
    <div className="mx-auto w-full max-w-[880px] px-4 py-5 md:px-6">
      <PageHeader title="搜索" desc="全库知识原子检索(匹配主张与依据文本,支持组合词)" />

      <form
        role="search"
        onSubmit={(e) => {
          e.preventDefault();
          if (composing) return;
          setParam("q", input.trim());
        }}
        className="mb-3 flex flex-wrap gap-2"
      >
        {/* min width keeps the search box usable when filters wrap to the next
            line on narrow screens (measured: input shrank to 110px at 375w) */}
        <div className="relative min-w-[220px] flex-[1_1_220px]">
          <SearchIcon size={15} className="absolute left-3 top-1/2 -translate-y-1/2 text-muted" />
          <Input
            aria-label="搜索知识原子"
            autoFocus={autoFocus}
            placeholder="如:防水 高度 / 插座 / 留缝"
            value={input}
            onCompositionStart={() => setComposing(true)}
            onCompositionEnd={(e) => {
              setComposing(false);
              setInput(e.currentTarget.value);
            }}
            onChange={(e) => setInput(e.target.value)}
            className="pl-9"
          />
        </div>
        <Select
          aria-label="按工种筛选"
          value={category}
          onChange={(e) => setParam("category", e.target.value)}
          className="w-[104px]"
        >
          <option value="">全部工种</option>
          {facets.data?.categories.map((c) => (
            <option key={c} value={c}>
              {c}
            </option>
          ))}
        </Select>
        <Select
          aria-label="按空间筛选"
          value={space}
          onChange={(e) => setParam("space", e.target.value)}
          className="w-[104px]"
        >
          <option value="">全部空间</option>
          {facets.data?.spaces.map((s) => (
            <option key={s} value={s}>
              {s}
            </option>
          ))}
        </Select>
        <Select
          aria-label="按装修阶段筛选"
          value={stage}
          onChange={(e) => setParam("stage", e.target.value)}
          className="w-[104px]"
        >
          <option value="">全部阶段</option>
          {facets.data?.stages.map((s) => (
            <option key={s} value={s}>
              {s}
            </option>
          ))}
        </Select>
        <Select
          aria-label="按知识维度筛选"
          value={dimension}
          onChange={(e) => setParam("dimension", e.target.value)}
          className="w-[104px]"
        >
          <option value="">全部维度</option>
          {facets.data?.dimensions.map((d) => (
            <option key={d} value={d}>
              {d}
            </option>
          ))}
        </Select>
      </form>

      {results.isError ? (
        <ErrorState error={results.error} onRetry={() => void results.refetch()} context="搜索" />
      ) : results.isPending ? (
        <ListSkeleton rows={6} />
      ) : results.isFetching ? (
        <InlineSpinner label="搜索中…" />
      ) : results.data!.results.length === 0 && page === 1 ? (
        <EmptyState
          icon={<SearchIcon size={30} />}
          title={q ? `没有 "${q}" 的匹配结果` : "当前筛选下暂无知识"}
          desc="尝试更短的词,或清空筛选条件。"
        />
      ) : (
        <>
          {changedDuringPaging && <div role="status" className="mb-3 rounded-ctl border border-st-wait/30 bg-st-wait/5 p-3 text-sm">
            <p>知识库在翻页期间发生变化，结果位置可能已调整。</p>
            <Button size="sm" variant="outline" className="mt-2" onClick={() => { void client.invalidateQueries({ queryKey: ["search"] }); setParam("page", "1"); }}>刷新并返回第一页</Button>
          </div>}
          <p className="mb-2.5 text-[12.5px] text-muted">
            共 {results.data!.total ?? results.data!.results.length} 条结果 · 本页 {results.data!.results.length} 条{!q.trim() ? " · 筛选浏览" : ""}
          </p>
          {q.trim() && results.data!.material_relevance === "weak" && (
            <p className="mb-2.5 rounded-ctl border border-st-wait/30 bg-st-wait/5 px-3 py-2 text-[12.5px] text-st-wait">
              以下条目与搜索词只有个别字面重合，可能不是你要找的内容。
            </p>
          )}
          <div className="space-y-2">
            {results.data!.results.map((r) => (
              <ResultCard key={r.id} row={r} tokens={tokens} />
            ))}
          </div>
          <nav aria-label="搜索结果分页" className="mt-4 flex flex-wrap items-center justify-between gap-2">
            <Button variant="outline" disabled={page <= 1} onClick={() => setParam("page", String(page - 1))}>上一页</Button>
            <span className="text-sm text-muted">第 {page} 页</span>
            <Button variant="outline" disabled={!results.data!.has_more} onClick={() => setParam("page", String(page + 1))}>下一页</Button>
          </nav>
        </>
      )}
    </div>
  );
}

function ResultCard({ row, tokens }: { row: SearchRow; tokens: string[] }) {
  const timeLabel = row.ms == null ? "时间未知" : fmtMs(row.ms);
  const cond = Object.entries(row.conditions ?? {}).filter(
    ([k, v]) => k !== "_notes" && v !== "" && v != null,
  );
  const card = (
    <article data-search-result={row.id} className="rounded-panel border border-line bg-surface p-3.5 transition-colors hover:border-acc-line">
        <div className="flex items-start gap-2">
          <PolarityBadge polarity={row.polarity} className="mt-0.5 shrink-0" />
          <p className="min-w-0 flex-1 text-[13.5px] font-medium leading-relaxed text-ink">
            <Highlight text={row.claim} tokens={tokens} />
          </p>
        </div>
        {row.evidence_text ? (
          <p className="mt-1 line-clamp-1 pl-1 text-[12px] text-muted">
            依据:<Highlight text={row.evidence_text} tokens={tokens} />
          </p>
        ) : null}
        {row.prices?.length ? (
          <div className="mt-1 flex flex-wrap gap-x-2 gap-y-0.5 pl-1 text-[12px] text-muted">
            <span className="shrink-0">价格:</span>
            {row.prices?.map((p, i) => (
              <span key={i} className="whitespace-nowrap">
                {p.object} {p.amount}
                {p.unit ?? ""}
                {p.price_kind ? `(${p.price_kind})` : "(未注明口径)"}
              </span>
            ))}
          </div>
        ) : null}
        <div className="mt-1.5 flex flex-wrap items-center gap-x-2.5 gap-y-1 pl-1 text-[11.5px] text-muted">
          <span>{row.category ?? "—"}</span>
          <span aria-hidden>·</span>
          <span>{row.space ?? "—"}</span>
          {row.stage ? (
            <>
              <span aria-hidden>·</span>
              <span>{row.stage}</span>
            </>
          ) : null}
          <DimensionBadge dimension={row.dimension} />
          <NatureBadge nature={row.evidence_nature} />
          {cond.length > 0 ? (
            <span
              className="min-w-0 truncate"
              title={cond.map(([k, v]) => `${k}=${String(v)}`).join(";")}
            >
              条件:{cond.map(([k, v]) => `${k}=${String(v)}`).join(";")}
            </span>
          ) : null}
          {row.mod ? <ModalityTag mod={row.mod} size="sm" /> : null}
          {row.video && <span className="font-mono tabular-nums">{timeLabel}</span>}
          <span className="min-w-0 truncate" title={row.video_title || row.video || undefined}>
            {row.video_title || row.video || "无来源"}
          </span>
        </div>
        <details className="mt-2 text-[12.5px] text-ink-2">
          <summary className="cursor-pointer py-1">条件、例外与价格口径</summary>
          <KnowledgeDetails knowledge={row} />
        </details>
        {row.video ? (
          <EvidenceLink
            className="mt-2 inline-flex min-h-9 items-center text-[12.5px] text-acc underline"
            to={videoEvidencePath(row.video, row.ms)}
            aria-label={`跳转到视频 ${row.video_title || row.video},${row.ms == null ? timeLabel : `时间 ${timeLabel}`}`}
          >
            查看视频证据 · {timeLabel}
          </EvidenceLink>
        ) : <p className="mt-2 text-[12px] text-muted">来源视频不可用</p>}
      </article>
  );
  // rows without a video render as a static card, not a dead "#" link that
  // stays keyboard-focusable (pointer-events-none only blocks the mouse)
  return card;
}

function Highlight({ text, tokens }: { text: string; tokens: string[] }) {
  if (tokens.length === 0) return <>{text}</>;
  const escaped = tokens.map((t) => t.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
  const re = new RegExp(`(${escaped.join("|")})`, "gi");
  const parts = text.split(re);
  // split() with a capture group places exactly the matched tokens at odd indices
  return (
    <>
      {parts.map((p, i) =>
        i % 2 === 1 ? (
          <mark key={i} className="rounded-[3px] bg-vis-bg px-0.5 text-vis">
            {p}
          </mark>
        ) : (
          <span key={i}>{p}</span>
        ),
      )}
    </>
  );
}
