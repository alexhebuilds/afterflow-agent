<script setup lang="ts">
import { ref } from 'vue'
import { RouterLink, useRoute, useRouter } from 'vue-router'
import { ArrowRight, CheckCircle2, LockKeyhole, ShieldCheck, UserRound } from '@lucide/vue'
import { usePortal } from './store'
const portal = usePortal()
const route = useRoute()
const router = useRouter()
const mode = ref<'login' | 'register'>('login')
const email = ref('')
const password = ref('')
const name = ref('')
const agreed = ref(false)
const error = ref('')
const busy = ref(false)
async function submit() {
  busy.value = true; error.value = ''
  try {
    await portal.authenticate(mode.value, { email: email.value, password: password.value, name: name.value })
    password.value = ''
    if (route.query.staff && portal.identity?.role !== 'seller') {
      error.value = '当前账号是买家账号，没有工作人员权限。'; return
    }
    const requested = typeof route.query.redirect === 'string' ? route.query.redirect : ''
    const target = requested && requested.startsWith('/') ? requested : portal.identity?.role === 'seller' ? '/agent' : '/support/start'
    await router.push(target)
  } catch (e) { error.value = (e as Error).message }
  finally { busy.value = false }
}
</script>
<template>
  <div class="auth-page page">
    <section class="auth-intro">
      <div class="auth-symbol"><ShieldCheck :size="24" /></div>
      <div class="eyebrow">{{ route.query.staff ? 'TRACEWEAVE STAFF' : 'TRACEWEAVE ACCOUNT' }}</div>
      <h1>{{ route.query.staff ? '进入服务工作台' : '让每项服务，都能从上次的位置继续。' }}</h1>
      <p>{{ route.query.staff ? '工作人员账号用于接管服务、回复买家和维护已核验知识。' : '登录后，服务进度、沟通记录和提交的材料会安全地保存在同一条服务轨迹中。' }}</p>
      <ul class="auth-benefits">
        <li><CheckCircle2 :size="17" /><span>跨设备查看服务进度与下一步</span></li>
        <li><CheckCircle2 :size="17" /><span>人工接力时自动继承已有上下文</span></li>
        <li><CheckCircle2 :size="17" /><span>订单材料仅在授权的服务内使用</span></li>
      </ul>
    </section>
    <form class="panel auth-form" @submit.prevent="submit">
      <div class="auth-form-heading"><span><LockKeyhole v-if="mode === 'login'" :size="19" /><UserRound v-else :size="19" /></span><div><h2>{{ mode === 'login' ? '登录账号' : '创建买家账号' }}</h2><p>{{ route.query.staff ? '使用已开通的工作人员账号' : '访问你的完整服务记录' }}</p></div></div>
      <div v-if="!route.query.staff" class="auth-segments" role="group" aria-label="账号操作"><button type="button" :class="{ active: mode === 'login' }" @click="mode = 'login'">登录</button><button type="button" :class="{ active: mode === 'register' }" @click="mode = 'register'">注册</button></div>
      <label v-if="mode === 'register'">如何称呼你<input v-model="name" required maxlength="80" autocomplete="name" placeholder="你的称呼"></label>
      <label>邮箱<input v-model="email" type="email" required autocomplete="username" maxlength="254" placeholder="name@example.com"></label>
      <label>密码<input v-model="password" type="password" required minlength="10" maxlength="128" :autocomplete="mode === 'login' ? 'current-password' : 'new-password'" placeholder="至少 10 位"></label>
      <p class="form-hint">{{ mode === 'register' ? '密码至少 10 位。邮箱用于登录和恢复服务记录。' : '工作人员账号由项目管理员开通。' }}</p>
      <label v-if="mode === 'register'" class="check-label"><input v-model="agreed" type="checkbox" required>我已阅读并同意 <RouterLink to="/legal/terms">服务条款</RouterLink> 和 <RouterLink to="/legal/privacy">隐私说明</RouterLink></label>
      <p v-if="error" class="error" role="alert">{{ error }}</p>
      <button class="button primary full" :disabled="busy || (mode === 'register' && !agreed)">{{ busy ? '正在提交…' : mode === 'login' ? '登录' : '创建账号' }}<ArrowRight :size="17" /></button>
      <RouterLink v-if="mode === 'login'" to="/support/contact#preferences" class="text-link">无法登录？联系支持</RouterLink>
      <RouterLink to="/" class="text-link">返回服务首页</RouterLink>
    </form>
  </div>
</template>
