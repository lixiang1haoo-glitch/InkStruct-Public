import { defineConfig } from 'vitepress'

const repository = 'https://github.com/lixiang1haoo-glitch/InkStruct-Public'


export default defineConfig({
  lang: 'zh-CN',
  title: 'InkStruct 墨构',
  description: '从一笔一画开始，用自己的笔迹排一份文档。',
  base: '/InkStruct-Public/',
  head: [['link', { rel: 'icon', type: 'image/svg+xml', href: '/InkStruct-Public/inkstruct.svg' }]],
  lastUpdated: true,
  themeConfig: {
    logo: { src: '/inkstruct.svg', alt: 'InkStruct 墨构' },
    nav: [
      { text: '文档首页', link: '/' },
      { text: '使用指南', link: '/guide/', activeMatch: '^/guide/' },
      { text: '开发者文档', link: '/developers/', activeMatch: '^/developers/' },
      { text: '下载', link: '/guide/install-windows' },
    ],
    sidebar: {
      '/guide/': [
        { text: '使用指南', link: '/guide/' },
        { text: '开始使用', items: [
          { text: '安装', link: '/guide/install-windows' },
          { text: '采集', link: '/guide/capture' },
          { text: '生成', link: '/guide/generate' },
          { text: '排版', link: '/guide/layout' },
          { text: '绘图', link: '/guide/drawing' },
          { text: '书写', link: '/guide/write' },
        ] },
        { text: '排版进阶', items: [
          { text: '用 Markdown 控制版面', link: '/guide/markdown' },
          { text: '表格、插图和局部设置', link: '/guide/elements' },
          { text: 'A4 物理笔记', link: '/guide/student-notes' },
        ] },
        { text: '资源库', items: [
          { text: '样本库', link: '/guide/samples' },
          { text: '字体库', link: '/guide/fonts' },
          { text: '模板库', link: '/guide/template-library' },
          { text: '插件库', link: '/guide/plugins' },
        ] },
        { text: '模板制作', items: [
          { text: '选择和制作模板', link: '/guide/templates' },
          { text: '单页循环 · A4 笔记纸', link: '/guide/physics-a4-template' },
          { text: '首页与续页 · 预印教案', link: '/guide/lesson-plan-template' },
        ] },
        { text: '设置参考', items: [
          { text: '文档和新建默认', link: '/guide/settings' },
          { text: '应用偏好', link: '/guide/app-settings' },
        ] },
        { text: '帮助与更新', items: [
          { text: '常见问题', link: '/guide/faq' },
          { text: '历史版本记录', link: '/guide/version-history' },
        ] },
      ],
      '/developers/': [
        { text: '开发者首页', link: '/developers/' },
        { text: '入门', items: [
          { text: 'CLI 与快速开始', link: '/developers/cli' },
        ] },
        { text: '文件协议与集成', items: [
          { text: '项目文档 .inkdoc', link: '/developers/inkdoc' },
          { text: '字体包 .inkfont', link: '/developers/inkfont' },
          { text: '排版输入与模板', link: '/developers/layout-inputs' },
          { text: '声明式插件', link: '/developers/plugins' },
        ] },
        { text: '源码与贡献', items: [
          { text: '采集、生成与字形来源', link: '/developers/glyph-sources' },
          { text: '架构与源码导航', link: '/developers/architecture' },
          { text: '构建、验证与贡献', link: '/developers/contributing' },
        ] },
      ],
    },
    outline: { level: [2, 3], label: '本页大纲' },
    search: {
      provider: 'local',
      options: {
        translations: {
          button: { buttonText: '搜索文档', buttonAriaLabel: '搜索文档' },
          modal: {
            displayDetails: '显示结果详情',
            resetButtonTitle: '清空搜索',
            backButtonTitle: '返回',
            noResultsText: '没有找到相关内容',
            footer: { selectText: '选择', navigateText: '切换', closeText: '关闭' },
          },
        },
      },
    },
    socialLinks: [{ icon: 'github', link: repository }],
    editLink: { pattern: `${repository}/edit/main/site/:path`, text: '在 GitHub 上编辑此页' },
    lastUpdated: { text: '最后更新', formatOptions: { dateStyle: 'medium' } },
    docFooter: { prev: '上一页', next: '下一页' },
    sidebarMenuLabel: '文档目录',
    returnToTopLabel: '回到顶部',
    darkModeSwitchLabel: '外观',
    footer: { message: 'InkStruct 墨构 · 开源手写排版工具', copyright: '项目源码采用 MIT 许可' },
  },
})
