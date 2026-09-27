<script setup lang="ts">
import { RouterLink, useRoute } from 'vue-router'
import { ArrowLeft } from '@lucide/vue'
import ServicePanel from './ServicePanel.vue'
const route = useRoute()
</script>
<template><div class="page detail-page"><RouterLink class="back-link" to="/support/services"><ArrowLeft :size="15" /> 我的服务</RouterLink><ServicePanel :service-ref="String(route.params.ref)" /></div></template>
