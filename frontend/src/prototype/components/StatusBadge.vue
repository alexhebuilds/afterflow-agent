<script setup lang="ts">
import { computed } from 'vue'

const props = defineProps<{ status: string }>()

const labels: Record<string, string> = {
  waiting_user: '待你处理',
  processing: '处理中',
  waiting_human: '等待人工',
  waiting_external: '等待回执',
  completed: '已完成',
  cancelled: '已取消',
  todo: '待处理',
  waiting: '等待中',
  draft: '草稿',
  review: '待审核',
  published: '已发布',
  rejected: '已驳回',
  archived: '已归档',
  pending: '待确认',
  approved: '已复核',
  confirmed: '已确认',
  buyer: '买家视角',
  visitor: '访客视角',
  seller: '工作人员视角',
}

const text = computed(() => labels[props.status] ?? props.status)
</script>

<template>
  <span class="pt-badge" :class="`is-${status}`">{{ text }}</span>
</template>
