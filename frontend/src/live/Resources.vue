<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { RouterLink, useRoute } from 'vue-router'
import { ArrowRight, ArrowUpRight, BookOpen, Search, ShieldCheck } from '@lucide/vue'
import { api, usePortal } from './store'
import type { Document, Passage } from './types'
const route = useRoute()
const portal = usePortal()
const query = ref('')
const documents = ref<Document[]>([])
const passages = ref<Passage[]>([])
const busy = ref(false)
const error = ref('')
const language = ref('all')
const kind = ref('')
const section = computed(() => route.path.split('/')[2] ?? 'search')
const filtered = computed(() => documents.value.filter(d => language.value === 'all' || d.language.startsWith(language.value)))
let generation = 0
async function search() {
  const current = ++generation; busy.value = true; error.value = ''
  try {
    const data = await api<{ documents: Document[]; passages: Passage[] }>(`/resources?q=${encodeURIComponent(query.value)}&kind=${encodeURIComponent(kind.value)}`)
    if (current !== generation) return
    documents.value = data.documents; passages.value = data.passages
  } catch (e) { error.value = (e as Error).message }
  finally { if (current === generation) busy.value = false }
}
watch(() => route.path, () => { query.value = ''; kind.value = section.value === 'manuals' ? 'manual' : ''; void search() }, { immediate: true })
</script>
<template>
  <div class="page resources-page">
    <nav class="subnav" aria-label="自助服务导航"><RouterLink to="/support/search">支持搜索</RouterLink><RouterLink to="/support/products">产品支持</RouterLink><RouterLink to="/support/manuals">说明书</RouterLink><RouterLink to="/support/orders">订单与质保</RouterLink><RouterLink to="/support/contact">联系支持</RouterLink></nav>
    <template v-if="section === 'orders'">
      <div class="resource-title"><div class="eyebrow">ORDER & WARRANTY</div><h1>订单与质保</h1><p>核实购买信息后，才能判断对应的售后服务资格。</p></div>
      <div class="panel unavailable"><ShieldCheck :size="34" :stroke-width="1.4" /><h2>订单查询暂不可用</h2><p>当前尚未接入商家的订单与质保系统，无法验证订单归属、查询物流或确认质保资格。</p><p>你可以在服务中上传购买凭证，由工作人员进一步核实。</p><RouterLink :to="portal.identity?.role === 'visitor' ? '/login' : '/'" class="button primary">{{ portal.identity?.role === 'visitor' ? '登录买家账号' : '发起服务并补充凭证' }}<ArrowRight :size="16" /></RouterLink><a class="text-link" href="https://service.eufy.com/" target="_blank" rel="noopener noreferrer">前往 eufy 官方支持 <ArrowUpRight :size="16" /></a></div>
    </template>
    <template v-else-if="section === 'contact'">
      <div class="resource-title"><div class="eyebrow">CONTACT SUPPORT</div><h1>让问题接着往下处理</h1><p>已有服务里继续沟通，工作人员可以看到此前的描述和材料。</p></div>
      <div class="contact-grid"><article class="panel"><h2>继续已有服务</h2><p>打开服务详情，点击“请求工作人员协助”。无需重新描述。</p><RouterLink to="/support/services" class="button primary">我的服务 <ArrowRight :size="16" /></RouterLink></article><article class="panel"><h2>第一次联系我们</h2><p>先描述问题，创建一项服务，再按需补充图片或凭证。</p><RouterLink to="/" class="button">开始一项服务 <ArrowRight :size="16" /></RouterLink></article></div>
      <div class="banner"><p>真人视频暂未接入。你仍可通过文字与附件完整说明情况。</p><a class="text-link" href="https://service.eufy.com/" target="_blank" rel="noopener noreferrer">eufy 官方支持 <ArrowUpRight :size="15" /></a></div>
    </template>
    <template v-else>
      <div class="resource-title"><div class="eyebrow">OFFICIAL PRODUCT RESOURCES</div><h1>{{ section === 'products' ? 'eufy S1 Pro' : section === 'manuals' ? '说明书与使用指南' : '查找问题的答案' }}</h1><p>{{ section === 'products' ? 'T2080 · RoboVac 扫地机器人。查阅对应型号的官方资料。' : '搜索说明书正文与官方支持目录，查看原始出处。' }}</p></div>
      <form class="resource-search" @submit.prevent="search"><Search :size="22" /><label class="sr-only" for="resource-query">搜索产品资料</label><input id="resource-query" v-model="query" placeholder="输入现象或关键词，例如：清洁、污水箱、滤网" maxlength="500"><button class="button primary" :disabled="busy">搜索</button></form>
      <div class="filters"><label>资料类型<select v-model="kind" @change="search"><option value="">全部资料</option><option value="manual">说明书</option><option value="article">支持文章</option><option value="video">视频</option></select></label><label>语言<select v-model="language"><option value="all">全部语言</option><option value="zh">中文</option><option value="en">英语</option></select></label><span class="quiet">原文链接来自 eufy 官方支持目录</span></div>
      <p v-if="error" class="error" role="alert">{{ error }}</p><p v-if="busy" class="empty" role="status">正在检索资料…</p>
      <template v-else>
        <section v-if="passages.length" class="passages"><h2>说明书中的相关内容</h2><article v-for="p in passages" :key="p.id" class="passage"><div class="eyebrow">原文摘录 · 第 {{ p.page }} 页</div><p>{{ p.content }}</p><a :href="p.url" target="_blank" rel="noopener noreferrer" class="text-link">{{ p.title }} <ArrowUpRight :size="15" /></a></article></section>
        <div class="section-heading"><h2>官方资料</h2><span class="quiet">{{ filtered.length }} 份</span></div>
        <div v-if="!filtered.length && !passages.length && !error" class="empty bordered"><BookOpen :size="30" /><h3>没有找到匹配资料</h3><p>试试更短的关键词，或在服务中描述问题。</p></div>
        <div class="document-list"><a v-for="doc in filtered" :key="doc.id" :href="doc.url" target="_blank" rel="noopener noreferrer" class="document-row"><BookOpen :size="21" :stroke-width="1.4" /><div><h3>{{ doc.title }}</h3><small>{{ { manual: '说明书', article: '支持文章', video: '视频' }[doc.kind] }} · {{ doc.language || '原文语言' }}{{ doc.indexed ? ' · 支持正文检索' : '' }}</small></div><ArrowUpRight :size="17" /></a></div>
      </template>
    </template>
  </div>
</template>
