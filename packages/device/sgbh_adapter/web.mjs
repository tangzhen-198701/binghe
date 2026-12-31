// SGBH template coordinates. These pure functions have no page or input access.
export const url = 'https://www.wanyiwan.top/game/sgbhsd'
export const area = Object.freeze({left:484, top:182, width:476, height:846})

export function validQuantityDrag(x,y,end) {
  if (![x,y].every(Number.isInteger) || !Number.isFinite(end) || y < 330 || y > 640) return false
  if (x === 117) return Number.isInteger(end) && end >= 117 && end <= 261
  return x >= 162 && x <= 393 && end >= 162 && end <= 393 && y <= 613
}

export function cityRoute(command, x, y, direction) {
  const routes = {left:[317,420,113,420],right:[113,420,317,420],
                  up:[233,568,233,273],down:[233,273,233,568]}
  if (command === 'quantityDrag') {
    if (!validQuantityDrag(x,y,direction))
      throw Error('数量滑块超出操作范围')
    routes.quantity = [x,y,direction,y]
    direction = 'quantity'
  }
  if (!['out','in',...Object.keys(routes)].includes(direction)) throw Error('未知的城内移动方向')
  return {direction, route: routes[direction]}
}

export function isScroll(command) {
  return ['scrollFormation','scrollTown','scrollTreasure','scrollTraining',
          'scrollDaily','scrollQuest','scrollSearch'].includes(command)
}

export function scrollRoute(command, direction, point) {
  const drawer = command === 'scrollTown'
  const treasure = command === 'scrollTreasure'
  const troops = command === 'scrollTraining'
  const dailyDown = command === 'scrollDaily' && direction === 'down'
  const formation = command === 'scrollFormation'
  const quest = command === 'scrollQuest'
  const tabs = command === 'scrollSearch' || troops
  if (tabs && direction !== undefined && !['left','right'].includes(direction)) throw Error('未知的搜索栏滚动方向')
  const slideLeft = tabs && direction === 'left'
  if ((drawer || treasure || (formation && direction !== undefined)) && !['up','down'].includes(direction)) throw Error('未知的列表滚动方向')
  // Drag through the middle of the drawer, away from its right-hand action buttons.
  const steps = drawer || treasure ? 16 : tabs ? 12 : quest ? 8 : 28
  const [left,top] = formation ? point(484+64,182+(direction === 'down' ? 385 : 590)) : troops
    ? point(484 + (slideLeft ? 389 : 87), 182 + 414)
    : treasure
    ? point(484 + 118, 182 + (direction === 'down' ? 690 : 390))
    : drawer
    ? point(484 + 110, 182 + (direction === 'down' ? 525 : 290))
    : point(tabs ? (slideLeft ? 895 : 590) : 722, tabs ? 926 : 182 + 846 * (quest ? .75 : dailyDown ? .32 : .72))
  const travel = formation ? (direction === 'down' ? -205 : 205)/846 : treasure ? (direction === 'down' ? 300 : -300) / 846
    : drawer ? (direction === 'down' ? 235 : -235) / 846
    : tabs ? 0 : steps * (quest ? .041 : dailyDown ? -.014 : .014)
  const horizontal = tabs ? (slideLeft ? -1 : 1) * (troops ? .37 : .64) : 0
  return {left, top, steps, travel, horizontal}
}
