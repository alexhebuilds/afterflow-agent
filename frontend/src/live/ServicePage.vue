<script setup lang="ts">
import { useRoute } from 'vue-router'
import ServicePanel from './ServicePanel.vue'
const route = useRoute()
</script>
<template><div class="detail-page"><ServicePanel :service-ref="String(route.params.ref)" /></div></template>
