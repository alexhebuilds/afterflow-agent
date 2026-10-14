<script setup lang="ts">
import { computed } from 'vue'
import { RouterLink, useRoute } from 'vue-router'
import { ArrowLeft, FileText, ShieldCheck } from '@lucide/vue'

const route = useRoute()
const privacy = computed(() => route.name === 'privacy')
</script>

<template>
  <div class="page legal-page">
    <RouterLink to="/" class="text-link"><ArrowLeft :size="15" />返回服务首页</RouterLink>
    <header>
      <component :is="privacy ? ShieldCheck : FileText" :size="25" />
      <div><div class="eyebrow">TRACEWEAVE POLICY</div><h1>{{ privacy ? '隐私说明' : '服务条款' }}</h1><p>更新日期：2026 年 10 月 14 日</p></div>
    </header>
    <article v-if="privacy">
      <h2>我们处理哪些信息</h2>
      <p>为建立并继续售后服务，我们处理你主动提交的问题描述、产品信息、消息和附件。订单、联系方式与地址仅在当前服务需要且获得授权时处理。</p>
      <h2>信息如何使用</h2>
      <p>信息用于故障理解、官方资料检索、人工接力、订单归属核验和服务进度记录。买家界面不展示内部评分、规则、工具参数或工作人员备注。</p>
      <h2>附件与敏感信息</h2>
      <p>请仅上传完成当前服务所必需的材料，并在上传前遮挡无关订单、地址和身份信息。每次访问附件都会重新校验当前身份与服务归属。</p>
      <h2>账号与访客记录</h2>
      <p>访客服务仅绑定当前设备的有效凭据。登录后只有在你明确确认时，访客记录才会绑定到买家账号。</p>
    </article>
    <article v-else>
      <h2>服务边界</h2>
      <p>TraceWeave 提供问题记录、排障引导、资料检索与人工协作。页面只展示已经保存或核验的状态，不把本地登记描述为品牌外部系统已经受理或完成。</p>
      <h2>用户确认</h2>
      <p>涉及订单、地址、补发、换货或退款的动作，需要完成归属验证，并在提交前展示不可变摘要供用户再次确认。</p>
      <h2>信息准确性</h2>
      <p>排障内容应结合产品型号和有来源的资料使用。无法确认产品、规则或外部结果时，系统会要求补充信息或转交工作人员。</p>
      <h2>终止与反馈</h2>
      <p>你可以停止当前自动处理、请求人工协助或结束服务。服务关闭后记录保持只读，并可提交一次服务评价。</p>
    </article>
    <footer><RouterLink to="/support/contact" class="button">联系支持</RouterLink></footer>
  </div>
</template>
