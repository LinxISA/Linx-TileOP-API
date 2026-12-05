#include <common/pto_tileop.hpp>
#include <cstdint>
using namespace pto;
using T=Tile<Location::Vec,uint16_t,32,2,BLayout::CubeM32,32,1>;
using P=Tile<Location::Vec,uint8_t,32,2,BLayout::CubeM32,32,1>;
alignas(4096) uint16_t input[32], output[32], again[32];
int main() {
  for(int i=0;i<32;++i) input[i]=(i%2)?7:0;
  global_tensor<uint16_t,RowMajor<32,1>> gi(input),go(output),ga(again);
  T source,yes,no,result; P pred;
  TLOAD(source,gi); TEXPANDS(yes,uint16_t(73)); TEXPANDS(no,uint16_t(19));
  TCMPS<CmpMode::EQ>(pred,source,uint16_t(0));
  // Keep the predicate alive across a scalar block and multiple consumers.
  asm volatile("" ::: "memory");
  TSEL(result,pred,yes,no); TSTORE(go,result);
  TSEL(result,pred,no,yes); TSTORE(ga,result);
  for(int i=0;i<32;++i)
    if(output[i] != (i%2 ? 19:73) || again[i] != (i%2 ? 73:19)) return 1;
  return 0;
}
