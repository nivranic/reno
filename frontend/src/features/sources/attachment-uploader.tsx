import { useEffect, useRef, useState, type ChangeEvent } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { uploadAttachment, personalKeys, type Attachment, type MutationEnvelope } from "@/lib/personal-api";
import { Button } from "@/components/ui/button";
import { MutationNotice, useReceiptMutation } from "@/features/project/use-receipt-mutation";
import { usePersonalProject } from "@/features/project/use-personal-project";
import { usePersonalDraft } from "@/features/project/use-personal-draft";
import {
  deletePendingAttachment,
  PendingAttachmentStoreError,
  readPendingAttachment,
  savePendingAttachment,
} from "@/lib/pending-attachment-store";

export function AttachmentUploader({ sourceId, projectId, epoch, disabled, capturePhoto, autoUpload, onReady, onFileSelected, draftKey: editKey }: { sourceId: string; projectId: string; epoch: number; disabled?: boolean; capturePhoto?: boolean; autoUpload?: boolean; onReady?: (attachment: Attachment) => void; onFileSelected?: (name: string | undefined) => void; draftKey?: string }) {
  const access = usePersonalProject(); const qc = useQueryClient();
  const scope = access.scope;
  const draftKey = editKey ?? `source:${sourceId}:attachment`;
  const { draft: file, setDraft: setFile, clear } = usePersonalDraft<File | undefined>({ scope, key: draftKey, label: "待上传附件", initial: () => undefined, describe: (file) => file ? `待上传文件：${file.name}\n大小：${file.size} 字节\n类型：${file.type || "未提供"}\n文件已暂存在本机浏览器，上传成功后删除。` : "未选择文件" });
  const [preview, setPreview] = useState(""); const [validation, setValidation] = useState("");
  const [keepNotice, setKeepNotice] = useState("");
  // Bumped whenever the selected file changes; a late IndexedDB read must not
  // overwrite a file the user picked while it was in flight.
  const pickVersion = useRef(0);
  // Serialize store writes: selecting, replacing and discarding the same key
  // must land in click order even when IndexedDB opens slowly.
  const storeOps = useRef<Promise<unknown>>(Promise.resolve());
  const enqueueStore = (operation: () => Promise<void>) => {
    storeOps.current = storeOps.current.then(operation, operation);
  };
  const setFileRef = useRef(setFile); setFileRef.current = setFile;
  const onFileSelectedRef = useRef(onFileSelected); onFileSelectedRef.current = onFileSelected;
  const upload = useReceiptMutation((body: MutationEnvelope<{ file: File }>, signal) => uploadAttachment(sourceId, body.changes.file, body.operation_id, body.primary_epoch, signal), (result) => {
    if (result.attachment.state !== "ready") { setValidation("附件尚未就绪，不能用于记录。请重新查询来源状态。"); return; }
    pickVersion.current++;
    setFile(undefined); clear(); onFileSelectedRef.current?.(undefined);
    if (scope && scope !== "unavailable") {
      enqueueStore(async () => {
        try { await deletePendingAttachment(scope, draftKey); }
        catch { setKeepNotice("附件已上传，但本机暂存未能删除；可点“清除待上传文件”后重试。"); }
      });
    }
    setKeepNotice("");
    void qc.invalidateQueries({ queryKey: personalKeys.sources(projectId) }); onReady?.(result.attachment);
  }, { enabled: access.uploadable && !disabled, owner: scope, draftKey });
  useEffect(() => {
    if (!scope || scope === "unavailable" || !sourceId) return;
    let cancelled = false;
    const version = pickVersion.current;
    setKeepNotice("");
    void readPendingAttachment(scope, draftKey).then((pending) => {
      if (cancelled || version !== pickVersion.current || !pending) return;
      const restored = new File([pending.blob], pending.name, { type: pending.type || "application/octet-stream", lastModified: pending.lastModified });
      setFileRef.current(restored);
      onFileSelectedRef.current?.(restored.name);
      setKeepNotice("已从本机恢复待上传文件；上传成功或清除后自动删除。");
    });
    return () => { cancelled = true; };
  }, [scope, draftKey, sourceId]);
  useEffect(() => { if (!file || !file.type.startsWith("image/")) { setPreview(""); return; } const url = URL.createObjectURL(file); setPreview(url); return () => URL.revokeObjectURL(url); }, [file]);
  // A capture-entry upload can fail while the phone is offline. Keep the same
  // operation id and retry once the browser reports connectivity, instead of
  // making the user notice and press the retry button in the field.
  const retrySame = useRef(upload.retrySame); retrySame.current = upload.retrySame;
  useEffect(() => {
    if (!autoUpload || !file || !upload.unknown) return;
    const retry = () => { if (navigator.onLine) retrySame.current(); };
    window.addEventListener("online", retry);
    return () => window.removeEventListener("online", retry);
  }, [autoUpload, file, upload.unknown]);
  const selectionDisabled = !access.uploadable || disabled || upload.isPending || upload.unknown;
  const cameraVisibility = navigator.maxTouchPoints > 0 ? "block" : "hidden pointer-coarse:block";
  const keep = (next: File) => {
    if (!scope || scope === "unavailable") { setKeepNotice("当前草稿范围未就绪，文件只在本页面保留；关闭页面后需重新选择。"); return; }
    const version = pickVersion.current;
    enqueueStore(async () => {
      try {
        const { durable } = await savePendingAttachment({ scope, key: draftKey, sourceId, file: next });
        if (version === pickVersion.current) setKeepNotice(durable ? "文件已暂存在本机，关闭或强杀页面后仍可恢复。" : "文件已暂存在本机；当前浏览器不支持严格持久化，强杀后可能丢失。");
      } catch (error) {
        if (version !== pickVersion.current) return;
        setKeepNotice(error instanceof PendingAttachmentStoreError && error.code === "QUOTA"
          ? "本机存储空间不足，文件只在本页面保留；请尽快上传或清除。"
          : "本机无法暂存文件，关闭页面后需重新选择。");
      }
    });
  };
  const choose = (event: ChangeEvent<HTMLInputElement>) => {
    const next = event.currentTarget.files?.[0];
    event.currentTarget.value = "";
    if (selectionDisabled || !next) return;
    setValidation(""); setKeepNotice(""); pickVersion.current++;
    setFile(undefined); onFileSelectedRef.current?.(undefined);
    const pdf = next.name.toLowerCase().endsWith(".pdf"); const image = /\.(jpe?g|png)$/i.test(next.name);
    if (!pdf && !image) { setValidation("只支持 JPEG、PNG 和 PDF；HEIC 请先转换后重选。"); return; }
    if (next.size > (pdf ? 20 : 10) * 1024 * 1024) { setValidation(pdf ? "PDF 不能超过 20 MiB。" : "图片不能超过 10 MiB。"); return; }
    setFile(next); onFileSelectedRef.current?.(next.name);
    keep(next);
    // The capture entry is already a deliberate "take a photo" action; save
    // the extra tap. Failures keep the file and the manual upload button.
    if (autoUpload) upload.submit({ file: next }, epoch);
  };
  const discard = () => {
    pickVersion.current++;
    setFile(undefined); onFileSelectedRef.current?.(undefined);
    setValidation(""); setKeepNotice("");
    if (scope && scope !== "unavailable") {
      enqueueStore(async () => {
        try { await deletePendingAttachment(scope, draftKey); }
        catch { setKeepNotice("本机暂存清除失败，请稍后重试。"); }
      });
    }
  };
  return <div className="space-y-2 rounded-ctl border border-line p-3">
    {capturePhoto && <label className={`${cameraVisibility} text-[13px] font-medium`}>拍摄现场照片<input type="file" accept="image/*" capture="environment" disabled={selectionDisabled} className="mt-2 block w-full text-xs" onChange={choose} /></label>}
    <label className="block text-[13px] font-medium">添加资料或现场照片<input aria-label="选择附件" type="file" accept=".jpg,.jpeg,.png,.pdf" disabled={selectionDisabled} className="mt-2 block w-full text-xs" onChange={choose} /></label>
    <p className="text-xs text-muted">图片最多 10 MiB，PDF 最多 20 MiB。选中的待上传文件会暂存在本机浏览器，关闭页面后仍可恢复；上传成功或清除后删除。</p>
    {file && <p className="text-xs text-muted">待上传：{file.name} · {(file.size / 1024).toFixed(1)} KiB</p>}{preview && <img src={preview} alt="待上传照片预览" className="max-h-48 rounded-ctl object-contain" />}
    <p className="text-xs text-muted">{keepNotice}</p>
    {validation && <p role="alert" className="text-xs text-st-wait">{validation}</p>}<MutationNotice mutation={upload} />
    <div className="flex flex-wrap items-center gap-2">
      <Button size="sm" variant="outline" disabled={selectionDisabled || !file} onClick={() => upload.submit({ file: file! }, epoch)}>{upload.isPending ? "正在上传…" : "上传所选文件"}</Button>
      {file && <Button size="sm" variant="ghost" disabled={upload.isPending} onClick={discard}>清除待上传文件</Button>}
    </div>
    {upload.isSuccess && !file && !validation && <p role="status" className="text-xs text-st-ok">附件已就绪，可用于保存记录。</p>}
  </div>;
}
