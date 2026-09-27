<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import { BookOpen, Clock3, ExternalLink, FileDown, FileText, PlayCircle, X } from '@lucide/vue'
import { useCatalogStore } from '../catalog'
import type { KnowledgeType, ResourceType } from '../types'

const catalog = useCatalogStore()
const closeButton = ref<HTMLButtonElement>()
const resource = computed(() => catalog.activeResource)
const paragraphs = computed(() => catalog.activeResourceBody
  .split('\n')
  .map(paragraph => paragraph.trim())
  .filter(Boolean))

const icons: Record<ResourceType, typeof BookOpen> = {
  article: BookOpen,
  download: FileText,
  video: PlayCircle,
}

const resourceLabels: Record<ResourceType, string> = {
  article: '官方支持文章',
  download: '官方文档',
  video: '官方教程视频',
}

const knowledgeLabels: Record<KnowledgeType, string> = {
  app_guide: 'App 指引',
  compliance: '合规文件',
  error_code: '错误码',
  faq: '常见问题',
  maintenance: '维护保养',
  manual: '用户手册',
  other_document: '其他文档',
  policy: '服务政策',
  product_info: '产品信息',
  quick_start: '快速入门',
  setup_guide: '安装设置',
  troubleshooting: '故障排查',
  video: '视频教程',
}

function formatDate(value: string | null) {
  return value ? value.slice(0, 10) : '官网未标注'
}

watch(resource, async value => {
  if (value) {
    await nextTick()
    closeButton.value?.focus()
  }
})
</script>

<template>
  <Teleport to="body">
    <div v-if="resource" class="pt-drawer-layer" role="presentation" @click.self="catalog.closeResource()">
      <aside class="pt-resource-drawer" role="dialog" aria-modal="true" :aria-labelledby="`resource-${resource.resource_id}`">
        <header>
          <div class="pt-resource-mark"><component :is="icons[resource.resource_type]" :size="20" /></div>
          <div>
            <p class="pt-kicker">{{ resourceLabels[resource.resource_type] }} · {{ knowledgeLabels[resource.knowledge_type] }}</p>
            <h2 :id="`resource-${resource.resource_id}`">{{ resource.title }}</h2>
          </div>
          <button ref="closeButton" class="pt-icon-button" aria-label="关闭资料" @click="catalog.closeResource()">
            <X :size="20" />
          </button>
        </header>

        <div class="pt-drawer-body">
          <div class="pt-resource-meta">
            <span><Clock3 :size="15" /> 更新于 {{ formatDate(resource.updated_at) }}</span>
            <span>{{ resource.language || '语言未标注' }}</span>
            <span v-if="resource.view_count !== null">{{ resource.view_count.toLocaleString() }} 次浏览</span>
          </div>

          <div v-if="resource.resource_type === 'video' && resource.video_url" class="pt-video-frame">
            <iframe
              :src="resource.video_url"
              :title="resource.title"
              loading="lazy"
              allow="accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; picture-in-picture"
              allowfullscreen
            />
          </div>

          <div v-else-if="resource.resource_type === 'download'" class="pt-media-state">
            <FileDown :size="34" />
            <strong>官方文档可直接打开</strong>
            <p>文件由 eufy 官方支持站托管，语言与版本以原文件为准。</p>
          </div>

          <p v-if="resource.summary" class="pt-resource-lead">{{ resource.summary }}</p>
          <div v-if="catalog.body_loading_id === resource.resource_id" class="pt-resource-loading">正在读取官方正文...</div>
          <div v-else-if="paragraphs.length" class="pt-resource-copy">
            <p v-for="(paragraph, index) in paragraphs" :key="`${index}-${paragraph.slice(0, 24)}`">{{ paragraph }}</p>
          </div>
          <div v-else-if="resource.resource_type === 'article'" class="pt-source-note">
            <BookOpen :size="16" />
            <div>
              <strong>官网未提供可展示正文</strong>
              <p>可打开原始页面查看当前公开内容。</p>
            </div>
          </div>

          <div class="pt-source-note">
            <ExternalLink :size="16" />
            <div>
              <strong>来源与分类依据</strong>
              <p>
                service.eufy.com ·
                {{ resource.knowledge_type_provenance === 'source_metadata' ? '官网元数据分类' : '按标题规则推断分类' }}
              </p>
            </div>
          </div>

          <a
            class="pt-button primary full"
            :href="resource.resource_type === 'video' && resource.video_url ? resource.video_url : resource.source_url"
            target="_blank"
            rel="noreferrer"
          >
            <ExternalLink :size="17" />
            {{ resource.resource_type === 'download' ? '打开官方文档' : resource.resource_type === 'video' ? '在新窗口播放' : '打开官网原文' }}
          </a>
        </div>
      </aside>
    </div>
  </Teleport>
</template>
