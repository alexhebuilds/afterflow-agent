export const MAX_UPLOAD_BYTES = 25 * 1024 * 1024
export const MAX_UPLOAD_MB = MAX_UPLOAD_BYTES / (1024 * 1024)

// 识别端最终使用 800px 输入；浏览器先压到 1600px，兼顾后续人工查看和上传速度。
const MAX_EDGE = 1600
const TARGET_UPLOAD_BYTES = 4 * 1024 * 1024
const QUALITY_STEPS = [0.82, 0.68, 0.52]

function rename(file: File, blob: Blob) {
  const extension = blob.type.replace('image/', '') || 'webp'
  const base = file.name.replace(/\.[^./\\]+$/, '') || 'image'
  return new File([blob], `${base}.${extension}`, { type: blob.type, lastModified: file.lastModified })
}

function toBlob(canvas: HTMLCanvasElement, type: string, quality: number) {
  return new Promise<Blob | null>(resolve => canvas.toBlob(resolve, type, quality))
}

async function encode(canvas: HTMLCanvasElement, quality: number) {
  const webp = await toBlob(canvas, 'image/webp', quality)
  // 个别浏览器不支持 WebP 编码，会静默按 PNG 返回（体积几乎不降），此时改用 JPEG
  if (webp?.type === 'image/webp') return webp
  return toBlob(canvas, 'image/jpeg', quality)
}

/**
 * 尺寸或体积偏大的图片在前端等比缩小并转码为 WebP，用户无需手动压缩。
 * 无法解码（如 HEIC）或压缩后仍超限时原样返回，由后续校验给出提示。
 */
export async function prepareImage(file: File): Promise<File> {
  if (!file.type.startsWith('image/')) return file
  let bitmap: ImageBitmap
  try {
    bitmap = await createImageBitmap(file)
  } catch {
    return file
  }
  try {
    if (Math.max(bitmap.width, bitmap.height) <= MAX_EDGE && file.size <= TARGET_UPLOAD_BYTES) {
      return file
    }
    const scale = Math.min(1, MAX_EDGE / Math.max(bitmap.width, bitmap.height))
    const canvas = document.createElement('canvas')
    canvas.width = Math.max(1, Math.round(bitmap.width * scale))
    canvas.height = Math.max(1, Math.round(bitmap.height * scale))
    const context = canvas.getContext('2d')
    if (!context) return file
    context.drawImage(bitmap, 0, 0, canvas.width, canvas.height)
    for (const quality of QUALITY_STEPS) {
      const blob = await encode(canvas, quality)
      if (blob && blob.size <= TARGET_UPLOAD_BYTES) return rename(file, blob)
    }
    return file
  } finally {
    bitmap.close()
  }
}
