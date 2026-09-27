<script setup lang="ts">
import { ref } from 'vue'
import { ArrowRight, LockKeyhole, Store, UserRound } from '@lucide/vue'
import { useRouter } from 'vue-router'
import { usePrototypeStore } from '../store'
import type { PrototypeRole } from '../types'

const store = usePrototypeStore()
const router = useRouter()
const email = ref('demo@traceweave.local')
const role = ref<PrototypeRole>(store.role === 'seller' ? 'seller' : 'buyer')

async function enter() {
  store.setRole(role.value)
  store.notify('已切换原型体验身份')
  await router.push(role.value === 'seller' ? '/prototype/staff/services' : '/prototype')
}

async function visit() {
  store.setRole('visitor')
  await router.push('/prototype')
}
</script>

<template>
  <div class="pt-login-page">
    <section class="pt-login-context">
      <p class="pt-kicker">PROTOTYPE IDENTITY</p>
      <h1>用不同视角检查<br>同一条服务轨迹</h1>
      <p>身份切换只用于体验信息架构，不执行真实认证。正式系统必须由后端校验角色和对象权限。</p>
      <div class="pt-login-facts">
        <span><b>Visitor</b> 可浏览公开资料</span>
        <span><b>Buyer</b> 查看自己的服务与订单</span>
        <span><b>Seller</b> 处理队列、知识与产品档案</span>
      </div>
    </section>

    <form class="pt-login-form" @submit.prevent="enter">
      <LockKeyhole :size="27" />
      <div><p class="pt-kicker">LOCAL DEMO</p><h2>进入交互原型</h2></div>
      <label>示例邮箱<input v-model="email" type="email" required></label>
      <fieldset>
        <legend>体验身份</legend>
        <label :class="{ selected: role === 'buyer' }">
          <input v-model="role" type="radio" value="buyer">
          <UserRound :size="19" />
          <span><strong>买家</strong><small>产品、订单与个人服务</small></span>
        </label>
        <label :class="{ selected: role === 'seller' }">
          <input v-model="role" type="radio" value="seller">
          <Store :size="19" />
          <span><strong>工作人员</strong><small>服务处理与内容治理</small></span>
        </label>
      </fieldset>
      <button class="pt-button primary full" type="submit">进入{{ role === 'seller' ? '工作台' : '买家端' }} <ArrowRight :size="17" /></button>
      <button class="pt-text-link centered" type="button" @click="visit">以访客身份继续</button>
      <p class="pt-login-disclaimer">不会提交邮箱或密码，也不会写入现有业务数据库。</p>
    </form>
  </div>
</template>
