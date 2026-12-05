/** Collection assistant: platform-guided bookmarklet flow.
 * Bookmarklets are generated from the CURRENT origin (works on LAN/iOS,
 * never a hardcoded developer localhost). Config status comes from
 * /api/health — booleans only, secrets are never exposed to the client. */
import { useEffect, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useSearchParams } from "react-router";
import { BookmarkPlus, Check, Copy, ExternalLink, Info } from "lucide-react";
import { healthQuery, qk } from "@/lib/queries";
import { getToken, postConfigModel, postImportUrl } from "@/lib/api";
import { errMessage } from "@/app/query-utils";
import { PageHeader, ErrorState, RefreshWarning } from "@/components/shared/states";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Select } from "@/components/ui/field";
import { Skeleton } from "@/components/ui/skeleton";
import { Tabs } from "@/components/ui/tabs";
import { useToast } from "@/components/shared/toaster";
import { TaskStatusPanel } from "./task-status-panel";
import { SyncStatusPanel } from "./sync-status-panel";
import { BudgetPanel } from "./budget-panel";

/** Read the URL handed over by the Android share sheet (GET share_target).
 * Chrome may put the link in `url` or only in `text`, so both are checked. */
export function sharedUrlFrom(params: URLSearchParams): string {
  const direct = (params.get("url") ?? "").trim();
  if (/^https?:\/\/\S+$/i.test(direct)) return direct;
  const text = `${params.get("title") ?? ""} ${params.get("text") ?? ""}`;
  const match = text.match(/https?:\/\/[^\s"'<>，。；！？、）】]+/i);
  return match ? match[0].replace(/[),.;!?，。；！？、）】]+$/, "") : "";
}

export function bookmarkletCode(origin: string, token = "") {
  // The token is embedded only when one is configured. JSON.stringify is the
  // escape boundary: a token with quotes/backslashes must not break the script.
  const auth = token ? `,'X-Reno-Token':${JSON.stringify(token)}` : "";
  return (
    "javascript:(async()=>{const links=[...new Set([...document.querySelectorAll('a[href*=\"/video/\"]')]" +
    ".map(a=>a.href.split('#')[0]))];if(!links.length){alert('reno:本页没有视频链接,请先滚动加载');return;}" +
    `const r=await fetch('${origin}/api/import-batch',{method:'POST',headers:{'Content-Type':'application/json'${auth}},` +
    "body:JSON.stringify({urls:links})});const j=await r.json();" +
    "if(!r.ok){alert('reno:提交失败('+r.status+'),请回到reno核对鉴权与服务状态');return;}" +
    "alert(j.queued!==undefined?'reno:已接收 '+j.queued+' 条链接,尚未确认家庭节点接单':'reno:已提交 '+links.length+' 个链接\\n新增'+j.imported+' 重复'+j.duplicate+' 失败'+j.failed);})()"
  );
}

export default function CollectPage() {
  const health = useQuery(healthQuery);
  const cloud = health.data?.node_role === "cloud";
  const local = !!health.data && !cloud;
  const toast = useToast();
  const qc = useQueryClient();
  const modelMut = useMutation({
    mutationFn: (m: string) => postConfigModel(m),
    onSuccess: (_d, m) => {
      void qc.invalidateQueries({ queryKey: qk.health });
      toast.success(`处理模型已切换:${m}(对之后的处理生效)`);
    },
    onError: (e) =>
      toast.error(`模型切换失败:${errMessage(e)}`, { key: "config-model" }),
  });
  const [platform, setPlatform] = useState<"douyin" | "bilibili">("douyin");
  const [searchParams, setSearchParams] = useSearchParams();
  const sharedUrl = sharedUrlFrom(searchParams);
  const sharedImport = useMutation({ mutationFn: (url: string) => postImportUrl(url) });
  const dismissShared = () => {
    const next = new URLSearchParams(searchParams);
    for (const key of ["url", "text", "title"]) next.delete(key);
    setSearchParams(next, { replace: true });
  };
  const origin = window.location.origin;
  const token = getToken();
  const bmCode = bookmarkletCode(origin, token);
  // React refuses to render javascript: URLs into href (security feature);
  // bookmarklets are the legitimate exception — set the attribute directly
  // so dragging the link to the bookmarks bar keeps working.
  const bmRef = useRef<HTMLAnchorElement>(null);
  useEffect(() => {
    bmRef.current?.setAttribute("href", bmCode);
  }, [bmCode]);

  const copyCode = async () => {
    try {
      await navigator.clipboard.writeText(bmCode);
      toast.success("书签代码已复制:新建书签并粘贴为网址即可");
    } catch {
      toast.error("复制失败,请手动复制代码框内容");
    }
  };

  return (
    <div className="mx-auto w-full max-w-[820px] px-4 py-5 md:px-6">
      <PageHeader
        title="采集助手"
        desc={cloud ? "把浏览器中已加载的视频链接提交到云端，在这里查看家庭节点的领取与完成状态。" : "在自己的浏览器中采集视频链接，查看本地处理进度与家庭同步状态。"}
      />

      {health.isError && !health.data ? (
        <div className="mb-4">
          <ErrorState error={health.error} onRetry={() => void health.refetch()} context="服务状态" />
        </div>
      ) : health.data ? (
        <div className="mb-4">
        {health.isError ? <RefreshWarning onRetry={() => void health.refetch()} /> : null}
        <div className="flex flex-wrap items-center gap-2 rounded-panel border border-line bg-surface px-4 py-3 text-[13px]">
          <span className="text-muted">服务状态:</span>
          <StatusChip ok={!health.isError} label={health.isError ? "reno 状态待刷新" : "reno 服务可访问"} />
          {cloud ? <Badge tone="neutral">云端接收节点</Badge> : <>
          <StatusChip ok={health.data.cookies_configured} label={health.data.cookies_configured ? "下载 cookie 已配置" : "下载 cookie 未配置(抖音下载需要)"} />
          <StatusChip ok={health.data.vlm_enabled} label={health.data.vlm_enabled ? "视觉理解开启" : "视觉理解关闭(降级模式)"} />
          <div className="ml-auto flex items-center gap-1.5">
            <span className="text-[11.5px] text-muted">处理模型</span>
            <Select
              aria-label="处理模型(原子化与判定共用,切换后对之后的处理生效)"
              value={health.data.atomize_model}
              disabled={modelMut.isPending}
              onChange={(e) => modelMut.mutate(e.target.value)}
              className="h-8 w-[150px] font-mono text-[11.5px]"
            >
              {(health.data.model_presets ?? []).map((m) => (
                <option key={m} value={m}>
                  {m}
                </option>
              ))}
            </Select>
          </div>
          </>}
        </div>
        </div>
      ) : (
        // reserve the status bar's height while health loads — inserting the
        // ~57px bar after fetch shifted every step card below (CLS)
        <Skeleton className="mb-4 h-[57px] w-full rounded-panel" />
      )}

      {sharedUrl ? (
        <section aria-label="从系统分享收到链接" className="mb-4 rounded-panel border border-acc-line bg-acc-soft p-3 text-[13px]">
          <p className="font-medium text-ink">从系统分享收到一条链接</p>
          <p className="mt-1 break-all text-[12.5px] text-ink-2">{sharedUrl}</p>
          <div className="mt-2 flex flex-wrap items-center gap-2">
            <Button size="sm" disabled={sharedImport.isPending} onClick={() => sharedImport.mutate(sharedUrl)}>
              {sharedImport.isPending ? "正在提交…" : "导入这条链接"}
            </Button>
            <Button size="sm" variant="ghost" disabled={sharedImport.isPending} onClick={dismissShared}>忽略</Button>
            {sharedImport.data ? <span role="status" className="text-st-ok">{sharedImport.data.status === "duplicate" ? "这条链接已在库中。" : "已提交导入；处理进度可在本页查看。"}</span> : null}
            {sharedImport.error ? <span role="alert" className="text-st-bad">{errMessage(sharedImport.error)}</span> : null}
          </div>
        </section>
      ) : null}

      <SyncStatusPanel />
      <BudgetPanel />
      {local ? <TaskStatusPanel /> : null}

      {/* platform tabs (shared Tabs component — same segmented look as
          conflicts filter / workbench mobile tabs) */}
      <Tabs
        ariaLabel="选择平台"
        className="mb-4"
        value={platform}
        onChange={setPlatform}
        items={[
          { value: "douyin", label: "抖音收藏" },
          { value: "bilibili", label: "B站收藏夹" },
        ]}
      />

      {platform === "douyin" ? (
        <StepCard
          n={1}
          title="打开抖音「我的收藏」页"
          desc={
            <>
              浏览器登录抖音后打开
              <code className="mx-1 rounded bg-surface-2 px-1.5 py-0.5 font-mono text-[12px]">
                www.douyin.com/user/self?showTab=favorite_collection
              </code>
              ,向下滚动加载出想导入的视频。
            </>
          }
        />
      ) : (
        <StepCard
          n={1}
          title={local ? "打开B站收藏夹页(或用整夹自动导入)" : "打开B站收藏夹页"}
          desc={
            <>
              打开
              <code className="mx-1 rounded bg-surface-2 px-1.5 py-0.5 font-mono text-[12px]">
                space.bilibili.com/&lt;你的ID&gt;/favlist?fid=&lt;夹ID&gt;
              </code>
              并滚动加载。{local ? <>或整夹自动:
              <code className="mx-1 rounded bg-surface-2 px-1.5 py-0.5 font-mono text-[12px]">
                python -m reno import-favlist "收藏夹完整链接"
              </code>
              (私密夹需在 config.local.json 配 ytdlp_cookies)。</> : null}
            </>
          }
        />
      )}

      <StepCard
        n={2}
        title="安装采集书签(拖到书签栏,或复制代码手动新建)"
        desc={cloud ? `书签会把当前页面已加载的视频链接批量提交到 ${origin}。请使用本页生成的书签，保持接收地址一致。` : `书签会把当前页面已加载的视频链接批量提交到 ${origin}。地址在局域网其它设备(如 iPhone)上同样以这里显示的地址为准——不要写 localhost。`}
      >
        <div className="mt-3 space-y-2.5">
          <a
            ref={bmRef}
            href="#"
            draggable
            onClick={(e) => e.preventDefault()}
            className="inline-flex cursor-grab items-center gap-2 rounded-ctl bg-[#e11d48] px-4 py-2.5 text-[13.5px] font-semibold text-white shadow-sm hover:brightness-110"
            title="拖动我到浏览器书签栏"
          >
            <BookmarkPlus size={15} /> ➦ 收藏页 → reno
          </a>
          <div className="flex items-start gap-2">
            <div className="min-w-0 flex-1 overflow-x-auto rounded-ctl border border-line bg-surface-2/60 p-2.5">
              <code className="block whitespace-pre font-mono text-[10.5px] leading-relaxed text-muted">
                {bmCode}
              </code>
            </div>
            <Button variant="outline" size="sm" onClick={() => void copyCode()} className="shrink-0">
              <Copy size={13} /> 复制
            </Button>
          </div>
          <p className="text-[11.5px] text-muted">提示:拖动到书签栏最稳;Safari 可先显示书签栏再拖。</p>
          {token ? <p className="text-[11.5px] text-st-wait">书签代码内含当前访问令牌，重新配置 auth_token 后需重新拖一次；请勿把这段代码分享给别人。</p> : null}
        </div>
      </StepCard>

      <StepCard
        n={3}
        title="在收藏页点书签,提交当前已加载的部分"
        desc="每次点击只提交「当前已加载」的链接，可分批多次；提交后回到本页查看队列与实际进度。"
      />

      {cloud ? <StepCard n={4} title="等待家庭节点领取与处理" desc="链接接收后会保留在云端队列。家庭节点在线时领取任务，在本地下载、提取知识并上传；云端确认发布后才显示完成。" /> : local ? <>
      <StepCard n={4} title="抖音视频下载的前提(一次性)" desc={
        <>
          抖音对无 cookie 的下载请求返回 403(yt-dlp 要求 fresh cookies,
          <b>不要求登录</b>)。在 <code className="rounded bg-surface-2 px-1 py-0.5 font-mono text-[12px]">config.local.json</code> 加
          <code className="mx-1 rounded bg-surface-2 px-1.5 py-0.5 font-mono text-[12px]">"ytdlp_cookies": "cookies.txt"</code>,
          用浏览器插件(如 Get cookies.txt)从 douyin.com 导出(退出登录状态导出也可以)。
        </>
      } />

      <StepCard
        n={5}
        title="处理节奏"
        desc="单日大批量(几十个视频)会触碰 coding plan 配额;建议分日处理。每个视频约 1-2 万 token,见 docs/cost-notes.md。"
      />
      </> : null}

      <div className="mt-5 rounded-panel border border-line bg-surface-2/40 p-4 text-[12.5px] leading-relaxed text-muted">
        <p className="mb-1.5 flex items-center gap-1.5 font-medium text-ink-2">
          <Info size={14} /> 常见问题
        </p>
        <ul className="list-disc space-y-1 pl-5">
          <li>书签无响应/报网络错误:确认 reno serve 正在运行,且书签里的地址与当前一致(本页自动生成,误手改会失效)。</li>
          <li>跨源被浏览器拦截:书签运行在 douyin/bilibili 页面上,后端已为这两个来源开 CORS 白名单;其它站点不支持。</li>
          <li>{cloud ? "手机使用：通过当前云端网址访问，家庭节点可在自己的网络中处理任务。" : "iPhone/iPad 使用:确保手机与运行 reno 的电脑在同一局域网,书签地址用本页显示的局域网 IP 形式,而不是 localhost。"}</li>
          <li>{local ? "书签采集只拿「链接列表」,真正的下载由 reno 后端完成(抖音需先配好第 4 步的 cookie)。" : "书签只提交链接；家庭节点离线时，队列会等待领取，不会显示为已经处理。"}</li>
        </ul>
        <p className="mt-2 flex items-center gap-1">
          <ExternalLink size={12} /> 详细文档见仓库
          <code className="rounded bg-surface-2 px-1.5 py-0.5 font-mono text-[11.5px]">
            docs/收藏夹批量导入.md
          </code>
        </p>
      </div>
    </div>
  );
}

function StatusChip({ ok, label }: { ok: boolean; label: string }) {
  return (
    <Badge tone={ok ? "ok" : "wait"}>
      {ok ? <Check size={11} /> : <Info size={11} />}
      {label}
    </Badge>
  );
}

function StepCard({
  n,
  title,
  desc,
  children,
}: {
  n: number;
  title: string;
  desc: React.ReactNode;
  children?: React.ReactNode;
}) {
  return (
    <section className="mb-3 rounded-panel border border-line bg-surface p-4">
      <h2 className="flex items-center gap-2 text-[14.5px] font-semibold text-ink">
        <span className="flex h-5 w-5 items-center justify-center rounded-full bg-acc-soft font-mono text-[11px] font-bold text-acc">
          {n}
        </span>
        {title}
      </h2>
      <p className="mt-1.5 text-[13px] leading-relaxed text-ink-2">{desc}</p>
      {children}
    </section>
  );
}

