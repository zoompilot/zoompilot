#include "pose.h"

namespace {
#define DIM 18
#define EDIM 18
#define MEDIM 18
typedef void (*Hfun)(double *, double *, double *);
const static double MAHA_THRESH_4 = 7.814727903251177;
const static double MAHA_THRESH_10 = 7.814727903251177;
const static double MAHA_THRESH_13 = 7.814727903251177;
const static double MAHA_THRESH_14 = 7.814727903251177;

/******************************************************************************
 *                      Code generated with SymPy 1.14.0                      *
 *                                                                            *
 *              See http://www.sympy.org/ for more information.               *
 *                                                                            *
 *                         This file is part of 'ekf'                         *
 ******************************************************************************/
void err_fun(double *nom_x, double *delta_x, double *out_5103320166956144949) {
   out_5103320166956144949[0] = delta_x[0] + nom_x[0];
   out_5103320166956144949[1] = delta_x[1] + nom_x[1];
   out_5103320166956144949[2] = delta_x[2] + nom_x[2];
   out_5103320166956144949[3] = delta_x[3] + nom_x[3];
   out_5103320166956144949[4] = delta_x[4] + nom_x[4];
   out_5103320166956144949[5] = delta_x[5] + nom_x[5];
   out_5103320166956144949[6] = delta_x[6] + nom_x[6];
   out_5103320166956144949[7] = delta_x[7] + nom_x[7];
   out_5103320166956144949[8] = delta_x[8] + nom_x[8];
   out_5103320166956144949[9] = delta_x[9] + nom_x[9];
   out_5103320166956144949[10] = delta_x[10] + nom_x[10];
   out_5103320166956144949[11] = delta_x[11] + nom_x[11];
   out_5103320166956144949[12] = delta_x[12] + nom_x[12];
   out_5103320166956144949[13] = delta_x[13] + nom_x[13];
   out_5103320166956144949[14] = delta_x[14] + nom_x[14];
   out_5103320166956144949[15] = delta_x[15] + nom_x[15];
   out_5103320166956144949[16] = delta_x[16] + nom_x[16];
   out_5103320166956144949[17] = delta_x[17] + nom_x[17];
}
void inv_err_fun(double *nom_x, double *true_x, double *out_614922871520517293) {
   out_614922871520517293[0] = -nom_x[0] + true_x[0];
   out_614922871520517293[1] = -nom_x[1] + true_x[1];
   out_614922871520517293[2] = -nom_x[2] + true_x[2];
   out_614922871520517293[3] = -nom_x[3] + true_x[3];
   out_614922871520517293[4] = -nom_x[4] + true_x[4];
   out_614922871520517293[5] = -nom_x[5] + true_x[5];
   out_614922871520517293[6] = -nom_x[6] + true_x[6];
   out_614922871520517293[7] = -nom_x[7] + true_x[7];
   out_614922871520517293[8] = -nom_x[8] + true_x[8];
   out_614922871520517293[9] = -nom_x[9] + true_x[9];
   out_614922871520517293[10] = -nom_x[10] + true_x[10];
   out_614922871520517293[11] = -nom_x[11] + true_x[11];
   out_614922871520517293[12] = -nom_x[12] + true_x[12];
   out_614922871520517293[13] = -nom_x[13] + true_x[13];
   out_614922871520517293[14] = -nom_x[14] + true_x[14];
   out_614922871520517293[15] = -nom_x[15] + true_x[15];
   out_614922871520517293[16] = -nom_x[16] + true_x[16];
   out_614922871520517293[17] = -nom_x[17] + true_x[17];
}
void H_mod_fun(double *state, double *out_8052736108059616805) {
   out_8052736108059616805[0] = 1.0;
   out_8052736108059616805[1] = 0.0;
   out_8052736108059616805[2] = 0.0;
   out_8052736108059616805[3] = 0.0;
   out_8052736108059616805[4] = 0.0;
   out_8052736108059616805[5] = 0.0;
   out_8052736108059616805[6] = 0.0;
   out_8052736108059616805[7] = 0.0;
   out_8052736108059616805[8] = 0.0;
   out_8052736108059616805[9] = 0.0;
   out_8052736108059616805[10] = 0.0;
   out_8052736108059616805[11] = 0.0;
   out_8052736108059616805[12] = 0.0;
   out_8052736108059616805[13] = 0.0;
   out_8052736108059616805[14] = 0.0;
   out_8052736108059616805[15] = 0.0;
   out_8052736108059616805[16] = 0.0;
   out_8052736108059616805[17] = 0.0;
   out_8052736108059616805[18] = 0.0;
   out_8052736108059616805[19] = 1.0;
   out_8052736108059616805[20] = 0.0;
   out_8052736108059616805[21] = 0.0;
   out_8052736108059616805[22] = 0.0;
   out_8052736108059616805[23] = 0.0;
   out_8052736108059616805[24] = 0.0;
   out_8052736108059616805[25] = 0.0;
   out_8052736108059616805[26] = 0.0;
   out_8052736108059616805[27] = 0.0;
   out_8052736108059616805[28] = 0.0;
   out_8052736108059616805[29] = 0.0;
   out_8052736108059616805[30] = 0.0;
   out_8052736108059616805[31] = 0.0;
   out_8052736108059616805[32] = 0.0;
   out_8052736108059616805[33] = 0.0;
   out_8052736108059616805[34] = 0.0;
   out_8052736108059616805[35] = 0.0;
   out_8052736108059616805[36] = 0.0;
   out_8052736108059616805[37] = 0.0;
   out_8052736108059616805[38] = 1.0;
   out_8052736108059616805[39] = 0.0;
   out_8052736108059616805[40] = 0.0;
   out_8052736108059616805[41] = 0.0;
   out_8052736108059616805[42] = 0.0;
   out_8052736108059616805[43] = 0.0;
   out_8052736108059616805[44] = 0.0;
   out_8052736108059616805[45] = 0.0;
   out_8052736108059616805[46] = 0.0;
   out_8052736108059616805[47] = 0.0;
   out_8052736108059616805[48] = 0.0;
   out_8052736108059616805[49] = 0.0;
   out_8052736108059616805[50] = 0.0;
   out_8052736108059616805[51] = 0.0;
   out_8052736108059616805[52] = 0.0;
   out_8052736108059616805[53] = 0.0;
   out_8052736108059616805[54] = 0.0;
   out_8052736108059616805[55] = 0.0;
   out_8052736108059616805[56] = 0.0;
   out_8052736108059616805[57] = 1.0;
   out_8052736108059616805[58] = 0.0;
   out_8052736108059616805[59] = 0.0;
   out_8052736108059616805[60] = 0.0;
   out_8052736108059616805[61] = 0.0;
   out_8052736108059616805[62] = 0.0;
   out_8052736108059616805[63] = 0.0;
   out_8052736108059616805[64] = 0.0;
   out_8052736108059616805[65] = 0.0;
   out_8052736108059616805[66] = 0.0;
   out_8052736108059616805[67] = 0.0;
   out_8052736108059616805[68] = 0.0;
   out_8052736108059616805[69] = 0.0;
   out_8052736108059616805[70] = 0.0;
   out_8052736108059616805[71] = 0.0;
   out_8052736108059616805[72] = 0.0;
   out_8052736108059616805[73] = 0.0;
   out_8052736108059616805[74] = 0.0;
   out_8052736108059616805[75] = 0.0;
   out_8052736108059616805[76] = 1.0;
   out_8052736108059616805[77] = 0.0;
   out_8052736108059616805[78] = 0.0;
   out_8052736108059616805[79] = 0.0;
   out_8052736108059616805[80] = 0.0;
   out_8052736108059616805[81] = 0.0;
   out_8052736108059616805[82] = 0.0;
   out_8052736108059616805[83] = 0.0;
   out_8052736108059616805[84] = 0.0;
   out_8052736108059616805[85] = 0.0;
   out_8052736108059616805[86] = 0.0;
   out_8052736108059616805[87] = 0.0;
   out_8052736108059616805[88] = 0.0;
   out_8052736108059616805[89] = 0.0;
   out_8052736108059616805[90] = 0.0;
   out_8052736108059616805[91] = 0.0;
   out_8052736108059616805[92] = 0.0;
   out_8052736108059616805[93] = 0.0;
   out_8052736108059616805[94] = 0.0;
   out_8052736108059616805[95] = 1.0;
   out_8052736108059616805[96] = 0.0;
   out_8052736108059616805[97] = 0.0;
   out_8052736108059616805[98] = 0.0;
   out_8052736108059616805[99] = 0.0;
   out_8052736108059616805[100] = 0.0;
   out_8052736108059616805[101] = 0.0;
   out_8052736108059616805[102] = 0.0;
   out_8052736108059616805[103] = 0.0;
   out_8052736108059616805[104] = 0.0;
   out_8052736108059616805[105] = 0.0;
   out_8052736108059616805[106] = 0.0;
   out_8052736108059616805[107] = 0.0;
   out_8052736108059616805[108] = 0.0;
   out_8052736108059616805[109] = 0.0;
   out_8052736108059616805[110] = 0.0;
   out_8052736108059616805[111] = 0.0;
   out_8052736108059616805[112] = 0.0;
   out_8052736108059616805[113] = 0.0;
   out_8052736108059616805[114] = 1.0;
   out_8052736108059616805[115] = 0.0;
   out_8052736108059616805[116] = 0.0;
   out_8052736108059616805[117] = 0.0;
   out_8052736108059616805[118] = 0.0;
   out_8052736108059616805[119] = 0.0;
   out_8052736108059616805[120] = 0.0;
   out_8052736108059616805[121] = 0.0;
   out_8052736108059616805[122] = 0.0;
   out_8052736108059616805[123] = 0.0;
   out_8052736108059616805[124] = 0.0;
   out_8052736108059616805[125] = 0.0;
   out_8052736108059616805[126] = 0.0;
   out_8052736108059616805[127] = 0.0;
   out_8052736108059616805[128] = 0.0;
   out_8052736108059616805[129] = 0.0;
   out_8052736108059616805[130] = 0.0;
   out_8052736108059616805[131] = 0.0;
   out_8052736108059616805[132] = 0.0;
   out_8052736108059616805[133] = 1.0;
   out_8052736108059616805[134] = 0.0;
   out_8052736108059616805[135] = 0.0;
   out_8052736108059616805[136] = 0.0;
   out_8052736108059616805[137] = 0.0;
   out_8052736108059616805[138] = 0.0;
   out_8052736108059616805[139] = 0.0;
   out_8052736108059616805[140] = 0.0;
   out_8052736108059616805[141] = 0.0;
   out_8052736108059616805[142] = 0.0;
   out_8052736108059616805[143] = 0.0;
   out_8052736108059616805[144] = 0.0;
   out_8052736108059616805[145] = 0.0;
   out_8052736108059616805[146] = 0.0;
   out_8052736108059616805[147] = 0.0;
   out_8052736108059616805[148] = 0.0;
   out_8052736108059616805[149] = 0.0;
   out_8052736108059616805[150] = 0.0;
   out_8052736108059616805[151] = 0.0;
   out_8052736108059616805[152] = 1.0;
   out_8052736108059616805[153] = 0.0;
   out_8052736108059616805[154] = 0.0;
   out_8052736108059616805[155] = 0.0;
   out_8052736108059616805[156] = 0.0;
   out_8052736108059616805[157] = 0.0;
   out_8052736108059616805[158] = 0.0;
   out_8052736108059616805[159] = 0.0;
   out_8052736108059616805[160] = 0.0;
   out_8052736108059616805[161] = 0.0;
   out_8052736108059616805[162] = 0.0;
   out_8052736108059616805[163] = 0.0;
   out_8052736108059616805[164] = 0.0;
   out_8052736108059616805[165] = 0.0;
   out_8052736108059616805[166] = 0.0;
   out_8052736108059616805[167] = 0.0;
   out_8052736108059616805[168] = 0.0;
   out_8052736108059616805[169] = 0.0;
   out_8052736108059616805[170] = 0.0;
   out_8052736108059616805[171] = 1.0;
   out_8052736108059616805[172] = 0.0;
   out_8052736108059616805[173] = 0.0;
   out_8052736108059616805[174] = 0.0;
   out_8052736108059616805[175] = 0.0;
   out_8052736108059616805[176] = 0.0;
   out_8052736108059616805[177] = 0.0;
   out_8052736108059616805[178] = 0.0;
   out_8052736108059616805[179] = 0.0;
   out_8052736108059616805[180] = 0.0;
   out_8052736108059616805[181] = 0.0;
   out_8052736108059616805[182] = 0.0;
   out_8052736108059616805[183] = 0.0;
   out_8052736108059616805[184] = 0.0;
   out_8052736108059616805[185] = 0.0;
   out_8052736108059616805[186] = 0.0;
   out_8052736108059616805[187] = 0.0;
   out_8052736108059616805[188] = 0.0;
   out_8052736108059616805[189] = 0.0;
   out_8052736108059616805[190] = 1.0;
   out_8052736108059616805[191] = 0.0;
   out_8052736108059616805[192] = 0.0;
   out_8052736108059616805[193] = 0.0;
   out_8052736108059616805[194] = 0.0;
   out_8052736108059616805[195] = 0.0;
   out_8052736108059616805[196] = 0.0;
   out_8052736108059616805[197] = 0.0;
   out_8052736108059616805[198] = 0.0;
   out_8052736108059616805[199] = 0.0;
   out_8052736108059616805[200] = 0.0;
   out_8052736108059616805[201] = 0.0;
   out_8052736108059616805[202] = 0.0;
   out_8052736108059616805[203] = 0.0;
   out_8052736108059616805[204] = 0.0;
   out_8052736108059616805[205] = 0.0;
   out_8052736108059616805[206] = 0.0;
   out_8052736108059616805[207] = 0.0;
   out_8052736108059616805[208] = 0.0;
   out_8052736108059616805[209] = 1.0;
   out_8052736108059616805[210] = 0.0;
   out_8052736108059616805[211] = 0.0;
   out_8052736108059616805[212] = 0.0;
   out_8052736108059616805[213] = 0.0;
   out_8052736108059616805[214] = 0.0;
   out_8052736108059616805[215] = 0.0;
   out_8052736108059616805[216] = 0.0;
   out_8052736108059616805[217] = 0.0;
   out_8052736108059616805[218] = 0.0;
   out_8052736108059616805[219] = 0.0;
   out_8052736108059616805[220] = 0.0;
   out_8052736108059616805[221] = 0.0;
   out_8052736108059616805[222] = 0.0;
   out_8052736108059616805[223] = 0.0;
   out_8052736108059616805[224] = 0.0;
   out_8052736108059616805[225] = 0.0;
   out_8052736108059616805[226] = 0.0;
   out_8052736108059616805[227] = 0.0;
   out_8052736108059616805[228] = 1.0;
   out_8052736108059616805[229] = 0.0;
   out_8052736108059616805[230] = 0.0;
   out_8052736108059616805[231] = 0.0;
   out_8052736108059616805[232] = 0.0;
   out_8052736108059616805[233] = 0.0;
   out_8052736108059616805[234] = 0.0;
   out_8052736108059616805[235] = 0.0;
   out_8052736108059616805[236] = 0.0;
   out_8052736108059616805[237] = 0.0;
   out_8052736108059616805[238] = 0.0;
   out_8052736108059616805[239] = 0.0;
   out_8052736108059616805[240] = 0.0;
   out_8052736108059616805[241] = 0.0;
   out_8052736108059616805[242] = 0.0;
   out_8052736108059616805[243] = 0.0;
   out_8052736108059616805[244] = 0.0;
   out_8052736108059616805[245] = 0.0;
   out_8052736108059616805[246] = 0.0;
   out_8052736108059616805[247] = 1.0;
   out_8052736108059616805[248] = 0.0;
   out_8052736108059616805[249] = 0.0;
   out_8052736108059616805[250] = 0.0;
   out_8052736108059616805[251] = 0.0;
   out_8052736108059616805[252] = 0.0;
   out_8052736108059616805[253] = 0.0;
   out_8052736108059616805[254] = 0.0;
   out_8052736108059616805[255] = 0.0;
   out_8052736108059616805[256] = 0.0;
   out_8052736108059616805[257] = 0.0;
   out_8052736108059616805[258] = 0.0;
   out_8052736108059616805[259] = 0.0;
   out_8052736108059616805[260] = 0.0;
   out_8052736108059616805[261] = 0.0;
   out_8052736108059616805[262] = 0.0;
   out_8052736108059616805[263] = 0.0;
   out_8052736108059616805[264] = 0.0;
   out_8052736108059616805[265] = 0.0;
   out_8052736108059616805[266] = 1.0;
   out_8052736108059616805[267] = 0.0;
   out_8052736108059616805[268] = 0.0;
   out_8052736108059616805[269] = 0.0;
   out_8052736108059616805[270] = 0.0;
   out_8052736108059616805[271] = 0.0;
   out_8052736108059616805[272] = 0.0;
   out_8052736108059616805[273] = 0.0;
   out_8052736108059616805[274] = 0.0;
   out_8052736108059616805[275] = 0.0;
   out_8052736108059616805[276] = 0.0;
   out_8052736108059616805[277] = 0.0;
   out_8052736108059616805[278] = 0.0;
   out_8052736108059616805[279] = 0.0;
   out_8052736108059616805[280] = 0.0;
   out_8052736108059616805[281] = 0.0;
   out_8052736108059616805[282] = 0.0;
   out_8052736108059616805[283] = 0.0;
   out_8052736108059616805[284] = 0.0;
   out_8052736108059616805[285] = 1.0;
   out_8052736108059616805[286] = 0.0;
   out_8052736108059616805[287] = 0.0;
   out_8052736108059616805[288] = 0.0;
   out_8052736108059616805[289] = 0.0;
   out_8052736108059616805[290] = 0.0;
   out_8052736108059616805[291] = 0.0;
   out_8052736108059616805[292] = 0.0;
   out_8052736108059616805[293] = 0.0;
   out_8052736108059616805[294] = 0.0;
   out_8052736108059616805[295] = 0.0;
   out_8052736108059616805[296] = 0.0;
   out_8052736108059616805[297] = 0.0;
   out_8052736108059616805[298] = 0.0;
   out_8052736108059616805[299] = 0.0;
   out_8052736108059616805[300] = 0.0;
   out_8052736108059616805[301] = 0.0;
   out_8052736108059616805[302] = 0.0;
   out_8052736108059616805[303] = 0.0;
   out_8052736108059616805[304] = 1.0;
   out_8052736108059616805[305] = 0.0;
   out_8052736108059616805[306] = 0.0;
   out_8052736108059616805[307] = 0.0;
   out_8052736108059616805[308] = 0.0;
   out_8052736108059616805[309] = 0.0;
   out_8052736108059616805[310] = 0.0;
   out_8052736108059616805[311] = 0.0;
   out_8052736108059616805[312] = 0.0;
   out_8052736108059616805[313] = 0.0;
   out_8052736108059616805[314] = 0.0;
   out_8052736108059616805[315] = 0.0;
   out_8052736108059616805[316] = 0.0;
   out_8052736108059616805[317] = 0.0;
   out_8052736108059616805[318] = 0.0;
   out_8052736108059616805[319] = 0.0;
   out_8052736108059616805[320] = 0.0;
   out_8052736108059616805[321] = 0.0;
   out_8052736108059616805[322] = 0.0;
   out_8052736108059616805[323] = 1.0;
}
void f_fun(double *state, double dt, double *out_1772961777482451125) {
   out_1772961777482451125[0] = atan2((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), -(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]));
   out_1772961777482451125[1] = asin(sin(dt*state[7])*cos(state[0])*cos(state[1]) - sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1]) + sin(state[1])*cos(dt*state[7])*cos(dt*state[8]));
   out_1772961777482451125[2] = atan2(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), -(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]));
   out_1772961777482451125[3] = dt*state[12] + state[3];
   out_1772961777482451125[4] = dt*state[13] + state[4];
   out_1772961777482451125[5] = dt*state[14] + state[5];
   out_1772961777482451125[6] = state[6];
   out_1772961777482451125[7] = state[7];
   out_1772961777482451125[8] = state[8];
   out_1772961777482451125[9] = state[9];
   out_1772961777482451125[10] = state[10];
   out_1772961777482451125[11] = state[11];
   out_1772961777482451125[12] = state[12];
   out_1772961777482451125[13] = state[13];
   out_1772961777482451125[14] = state[14];
   out_1772961777482451125[15] = state[15];
   out_1772961777482451125[16] = state[16];
   out_1772961777482451125[17] = state[17];
}
void F_fun(double *state, double dt, double *out_1264470315446835167) {
   out_1264470315446835167[0] = ((-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*cos(state[0])*cos(state[1]) - sin(state[0])*cos(dt*state[6])*cos(dt*state[7])*cos(state[1]))*(-(sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) - sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2)) + ((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*cos(state[0])*cos(state[1]) - sin(dt*state[6])*sin(state[0])*cos(dt*state[7])*cos(state[1]))*(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2));
   out_1264470315446835167[1] = ((-sin(dt*state[6])*sin(dt*state[8]) - sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*cos(state[1]) - (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*sin(state[1]) - sin(state[1])*cos(dt*state[6])*cos(dt*state[7])*cos(state[0]))*(-(sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) - sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2)) + (-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))*(-(sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*sin(state[1]) + (-sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) + sin(dt*state[8])*cos(dt*state[6]))*cos(state[1]) - sin(dt*state[6])*sin(state[1])*cos(dt*state[7])*cos(state[0]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2));
   out_1264470315446835167[2] = 0;
   out_1264470315446835167[3] = 0;
   out_1264470315446835167[4] = 0;
   out_1264470315446835167[5] = 0;
   out_1264470315446835167[6] = (-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))*(dt*cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]) + (-dt*sin(dt*state[6])*sin(dt*state[8]) - dt*sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-dt*sin(dt*state[6])*cos(dt*state[8]) + dt*sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2)) + (-(sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) - sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))*(-dt*sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]) + (-dt*sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) - dt*cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (dt*sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - dt*sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2));
   out_1264470315446835167[7] = (-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))*(-dt*sin(dt*state[6])*sin(dt*state[7])*cos(state[0])*cos(state[1]) + dt*sin(dt*state[6])*sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1]) - dt*sin(dt*state[6])*sin(state[1])*cos(dt*state[7])*cos(dt*state[8]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2)) + (-(sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) - sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))*(-dt*sin(dt*state[7])*cos(dt*state[6])*cos(state[0])*cos(state[1]) + dt*sin(dt*state[8])*sin(state[0])*cos(dt*state[6])*cos(dt*state[7])*cos(state[1]) - dt*sin(state[1])*cos(dt*state[6])*cos(dt*state[7])*cos(dt*state[8]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2));
   out_1264470315446835167[8] = ((dt*sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + dt*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (dt*sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - dt*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]))*(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2)) + ((dt*sin(dt*state[6])*sin(dt*state[8]) + dt*sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (-dt*sin(dt*state[6])*cos(dt*state[8]) + dt*sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]))*(-(sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) - sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2));
   out_1264470315446835167[9] = 0;
   out_1264470315446835167[10] = 0;
   out_1264470315446835167[11] = 0;
   out_1264470315446835167[12] = 0;
   out_1264470315446835167[13] = 0;
   out_1264470315446835167[14] = 0;
   out_1264470315446835167[15] = 0;
   out_1264470315446835167[16] = 0;
   out_1264470315446835167[17] = 0;
   out_1264470315446835167[18] = (-sin(dt*state[7])*sin(state[0])*cos(state[1]) - sin(dt*state[8])*cos(dt*state[7])*cos(state[0])*cos(state[1]))/sqrt(1 - pow(sin(dt*state[7])*cos(state[0])*cos(state[1]) - sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1]) + sin(state[1])*cos(dt*state[7])*cos(dt*state[8]), 2));
   out_1264470315446835167[19] = (-sin(dt*state[7])*sin(state[1])*cos(state[0]) + sin(dt*state[8])*sin(state[0])*sin(state[1])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))/sqrt(1 - pow(sin(dt*state[7])*cos(state[0])*cos(state[1]) - sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1]) + sin(state[1])*cos(dt*state[7])*cos(dt*state[8]), 2));
   out_1264470315446835167[20] = 0;
   out_1264470315446835167[21] = 0;
   out_1264470315446835167[22] = 0;
   out_1264470315446835167[23] = 0;
   out_1264470315446835167[24] = 0;
   out_1264470315446835167[25] = (dt*sin(dt*state[7])*sin(dt*state[8])*sin(state[0])*cos(state[1]) - dt*sin(dt*state[7])*sin(state[1])*cos(dt*state[8]) + dt*cos(dt*state[7])*cos(state[0])*cos(state[1]))/sqrt(1 - pow(sin(dt*state[7])*cos(state[0])*cos(state[1]) - sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1]) + sin(state[1])*cos(dt*state[7])*cos(dt*state[8]), 2));
   out_1264470315446835167[26] = (-dt*sin(dt*state[8])*sin(state[1])*cos(dt*state[7]) - dt*sin(state[0])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))/sqrt(1 - pow(sin(dt*state[7])*cos(state[0])*cos(state[1]) - sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1]) + sin(state[1])*cos(dt*state[7])*cos(dt*state[8]), 2));
   out_1264470315446835167[27] = 0;
   out_1264470315446835167[28] = 0;
   out_1264470315446835167[29] = 0;
   out_1264470315446835167[30] = 0;
   out_1264470315446835167[31] = 0;
   out_1264470315446835167[32] = 0;
   out_1264470315446835167[33] = 0;
   out_1264470315446835167[34] = 0;
   out_1264470315446835167[35] = 0;
   out_1264470315446835167[36] = ((sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[7]))*((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) - (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) - sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2)) + ((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[7]))*(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2));
   out_1264470315446835167[37] = (-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))*(-sin(dt*state[7])*sin(state[2])*cos(state[0])*cos(state[1]) + sin(dt*state[8])*sin(state[0])*sin(state[2])*cos(dt*state[7])*cos(state[1]) - sin(state[1])*sin(state[2])*cos(dt*state[7])*cos(dt*state[8]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2)) + ((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) - (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) - sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))*(-sin(dt*state[7])*cos(state[0])*cos(state[1])*cos(state[2]) + sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1])*cos(state[2]) - sin(state[1])*cos(dt*state[7])*cos(dt*state[8])*cos(state[2]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2));
   out_1264470315446835167[38] = ((-sin(state[0])*sin(state[2]) - sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))*(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2)) + ((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (-sin(state[0])*sin(state[1])*sin(state[2]) - cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) - sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))*((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) - (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) - sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2));
   out_1264470315446835167[39] = 0;
   out_1264470315446835167[40] = 0;
   out_1264470315446835167[41] = 0;
   out_1264470315446835167[42] = 0;
   out_1264470315446835167[43] = (-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))*(dt*(sin(state[0])*cos(state[2]) - sin(state[1])*sin(state[2])*cos(state[0]))*cos(dt*state[7]) - dt*(sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[7])*sin(dt*state[8]) - dt*sin(dt*state[7])*sin(state[2])*cos(dt*state[8])*cos(state[1]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2)) + ((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) - (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) - sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))*(dt*(-sin(state[0])*sin(state[2]) - sin(state[1])*cos(state[0])*cos(state[2]))*cos(dt*state[7]) - dt*(sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[7])*sin(dt*state[8]) - dt*sin(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2));
   out_1264470315446835167[44] = (dt*(sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*cos(dt*state[7])*cos(dt*state[8]) - dt*sin(dt*state[8])*sin(state[2])*cos(dt*state[7])*cos(state[1]))*(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2)) + (dt*(sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*cos(dt*state[7])*cos(dt*state[8]) - dt*sin(dt*state[8])*cos(dt*state[7])*cos(state[1])*cos(state[2]))*((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) - (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) - sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2));
   out_1264470315446835167[45] = 0;
   out_1264470315446835167[46] = 0;
   out_1264470315446835167[47] = 0;
   out_1264470315446835167[48] = 0;
   out_1264470315446835167[49] = 0;
   out_1264470315446835167[50] = 0;
   out_1264470315446835167[51] = 0;
   out_1264470315446835167[52] = 0;
   out_1264470315446835167[53] = 0;
   out_1264470315446835167[54] = 0;
   out_1264470315446835167[55] = 0;
   out_1264470315446835167[56] = 0;
   out_1264470315446835167[57] = 1;
   out_1264470315446835167[58] = 0;
   out_1264470315446835167[59] = 0;
   out_1264470315446835167[60] = 0;
   out_1264470315446835167[61] = 0;
   out_1264470315446835167[62] = 0;
   out_1264470315446835167[63] = 0;
   out_1264470315446835167[64] = 0;
   out_1264470315446835167[65] = 0;
   out_1264470315446835167[66] = dt;
   out_1264470315446835167[67] = 0;
   out_1264470315446835167[68] = 0;
   out_1264470315446835167[69] = 0;
   out_1264470315446835167[70] = 0;
   out_1264470315446835167[71] = 0;
   out_1264470315446835167[72] = 0;
   out_1264470315446835167[73] = 0;
   out_1264470315446835167[74] = 0;
   out_1264470315446835167[75] = 0;
   out_1264470315446835167[76] = 1;
   out_1264470315446835167[77] = 0;
   out_1264470315446835167[78] = 0;
   out_1264470315446835167[79] = 0;
   out_1264470315446835167[80] = 0;
   out_1264470315446835167[81] = 0;
   out_1264470315446835167[82] = 0;
   out_1264470315446835167[83] = 0;
   out_1264470315446835167[84] = 0;
   out_1264470315446835167[85] = dt;
   out_1264470315446835167[86] = 0;
   out_1264470315446835167[87] = 0;
   out_1264470315446835167[88] = 0;
   out_1264470315446835167[89] = 0;
   out_1264470315446835167[90] = 0;
   out_1264470315446835167[91] = 0;
   out_1264470315446835167[92] = 0;
   out_1264470315446835167[93] = 0;
   out_1264470315446835167[94] = 0;
   out_1264470315446835167[95] = 1;
   out_1264470315446835167[96] = 0;
   out_1264470315446835167[97] = 0;
   out_1264470315446835167[98] = 0;
   out_1264470315446835167[99] = 0;
   out_1264470315446835167[100] = 0;
   out_1264470315446835167[101] = 0;
   out_1264470315446835167[102] = 0;
   out_1264470315446835167[103] = 0;
   out_1264470315446835167[104] = dt;
   out_1264470315446835167[105] = 0;
   out_1264470315446835167[106] = 0;
   out_1264470315446835167[107] = 0;
   out_1264470315446835167[108] = 0;
   out_1264470315446835167[109] = 0;
   out_1264470315446835167[110] = 0;
   out_1264470315446835167[111] = 0;
   out_1264470315446835167[112] = 0;
   out_1264470315446835167[113] = 0;
   out_1264470315446835167[114] = 1;
   out_1264470315446835167[115] = 0;
   out_1264470315446835167[116] = 0;
   out_1264470315446835167[117] = 0;
   out_1264470315446835167[118] = 0;
   out_1264470315446835167[119] = 0;
   out_1264470315446835167[120] = 0;
   out_1264470315446835167[121] = 0;
   out_1264470315446835167[122] = 0;
   out_1264470315446835167[123] = 0;
   out_1264470315446835167[124] = 0;
   out_1264470315446835167[125] = 0;
   out_1264470315446835167[126] = 0;
   out_1264470315446835167[127] = 0;
   out_1264470315446835167[128] = 0;
   out_1264470315446835167[129] = 0;
   out_1264470315446835167[130] = 0;
   out_1264470315446835167[131] = 0;
   out_1264470315446835167[132] = 0;
   out_1264470315446835167[133] = 1;
   out_1264470315446835167[134] = 0;
   out_1264470315446835167[135] = 0;
   out_1264470315446835167[136] = 0;
   out_1264470315446835167[137] = 0;
   out_1264470315446835167[138] = 0;
   out_1264470315446835167[139] = 0;
   out_1264470315446835167[140] = 0;
   out_1264470315446835167[141] = 0;
   out_1264470315446835167[142] = 0;
   out_1264470315446835167[143] = 0;
   out_1264470315446835167[144] = 0;
   out_1264470315446835167[145] = 0;
   out_1264470315446835167[146] = 0;
   out_1264470315446835167[147] = 0;
   out_1264470315446835167[148] = 0;
   out_1264470315446835167[149] = 0;
   out_1264470315446835167[150] = 0;
   out_1264470315446835167[151] = 0;
   out_1264470315446835167[152] = 1;
   out_1264470315446835167[153] = 0;
   out_1264470315446835167[154] = 0;
   out_1264470315446835167[155] = 0;
   out_1264470315446835167[156] = 0;
   out_1264470315446835167[157] = 0;
   out_1264470315446835167[158] = 0;
   out_1264470315446835167[159] = 0;
   out_1264470315446835167[160] = 0;
   out_1264470315446835167[161] = 0;
   out_1264470315446835167[162] = 0;
   out_1264470315446835167[163] = 0;
   out_1264470315446835167[164] = 0;
   out_1264470315446835167[165] = 0;
   out_1264470315446835167[166] = 0;
   out_1264470315446835167[167] = 0;
   out_1264470315446835167[168] = 0;
   out_1264470315446835167[169] = 0;
   out_1264470315446835167[170] = 0;
   out_1264470315446835167[171] = 1;
   out_1264470315446835167[172] = 0;
   out_1264470315446835167[173] = 0;
   out_1264470315446835167[174] = 0;
   out_1264470315446835167[175] = 0;
   out_1264470315446835167[176] = 0;
   out_1264470315446835167[177] = 0;
   out_1264470315446835167[178] = 0;
   out_1264470315446835167[179] = 0;
   out_1264470315446835167[180] = 0;
   out_1264470315446835167[181] = 0;
   out_1264470315446835167[182] = 0;
   out_1264470315446835167[183] = 0;
   out_1264470315446835167[184] = 0;
   out_1264470315446835167[185] = 0;
   out_1264470315446835167[186] = 0;
   out_1264470315446835167[187] = 0;
   out_1264470315446835167[188] = 0;
   out_1264470315446835167[189] = 0;
   out_1264470315446835167[190] = 1;
   out_1264470315446835167[191] = 0;
   out_1264470315446835167[192] = 0;
   out_1264470315446835167[193] = 0;
   out_1264470315446835167[194] = 0;
   out_1264470315446835167[195] = 0;
   out_1264470315446835167[196] = 0;
   out_1264470315446835167[197] = 0;
   out_1264470315446835167[198] = 0;
   out_1264470315446835167[199] = 0;
   out_1264470315446835167[200] = 0;
   out_1264470315446835167[201] = 0;
   out_1264470315446835167[202] = 0;
   out_1264470315446835167[203] = 0;
   out_1264470315446835167[204] = 0;
   out_1264470315446835167[205] = 0;
   out_1264470315446835167[206] = 0;
   out_1264470315446835167[207] = 0;
   out_1264470315446835167[208] = 0;
   out_1264470315446835167[209] = 1;
   out_1264470315446835167[210] = 0;
   out_1264470315446835167[211] = 0;
   out_1264470315446835167[212] = 0;
   out_1264470315446835167[213] = 0;
   out_1264470315446835167[214] = 0;
   out_1264470315446835167[215] = 0;
   out_1264470315446835167[216] = 0;
   out_1264470315446835167[217] = 0;
   out_1264470315446835167[218] = 0;
   out_1264470315446835167[219] = 0;
   out_1264470315446835167[220] = 0;
   out_1264470315446835167[221] = 0;
   out_1264470315446835167[222] = 0;
   out_1264470315446835167[223] = 0;
   out_1264470315446835167[224] = 0;
   out_1264470315446835167[225] = 0;
   out_1264470315446835167[226] = 0;
   out_1264470315446835167[227] = 0;
   out_1264470315446835167[228] = 1;
   out_1264470315446835167[229] = 0;
   out_1264470315446835167[230] = 0;
   out_1264470315446835167[231] = 0;
   out_1264470315446835167[232] = 0;
   out_1264470315446835167[233] = 0;
   out_1264470315446835167[234] = 0;
   out_1264470315446835167[235] = 0;
   out_1264470315446835167[236] = 0;
   out_1264470315446835167[237] = 0;
   out_1264470315446835167[238] = 0;
   out_1264470315446835167[239] = 0;
   out_1264470315446835167[240] = 0;
   out_1264470315446835167[241] = 0;
   out_1264470315446835167[242] = 0;
   out_1264470315446835167[243] = 0;
   out_1264470315446835167[244] = 0;
   out_1264470315446835167[245] = 0;
   out_1264470315446835167[246] = 0;
   out_1264470315446835167[247] = 1;
   out_1264470315446835167[248] = 0;
   out_1264470315446835167[249] = 0;
   out_1264470315446835167[250] = 0;
   out_1264470315446835167[251] = 0;
   out_1264470315446835167[252] = 0;
   out_1264470315446835167[253] = 0;
   out_1264470315446835167[254] = 0;
   out_1264470315446835167[255] = 0;
   out_1264470315446835167[256] = 0;
   out_1264470315446835167[257] = 0;
   out_1264470315446835167[258] = 0;
   out_1264470315446835167[259] = 0;
   out_1264470315446835167[260] = 0;
   out_1264470315446835167[261] = 0;
   out_1264470315446835167[262] = 0;
   out_1264470315446835167[263] = 0;
   out_1264470315446835167[264] = 0;
   out_1264470315446835167[265] = 0;
   out_1264470315446835167[266] = 1;
   out_1264470315446835167[267] = 0;
   out_1264470315446835167[268] = 0;
   out_1264470315446835167[269] = 0;
   out_1264470315446835167[270] = 0;
   out_1264470315446835167[271] = 0;
   out_1264470315446835167[272] = 0;
   out_1264470315446835167[273] = 0;
   out_1264470315446835167[274] = 0;
   out_1264470315446835167[275] = 0;
   out_1264470315446835167[276] = 0;
   out_1264470315446835167[277] = 0;
   out_1264470315446835167[278] = 0;
   out_1264470315446835167[279] = 0;
   out_1264470315446835167[280] = 0;
   out_1264470315446835167[281] = 0;
   out_1264470315446835167[282] = 0;
   out_1264470315446835167[283] = 0;
   out_1264470315446835167[284] = 0;
   out_1264470315446835167[285] = 1;
   out_1264470315446835167[286] = 0;
   out_1264470315446835167[287] = 0;
   out_1264470315446835167[288] = 0;
   out_1264470315446835167[289] = 0;
   out_1264470315446835167[290] = 0;
   out_1264470315446835167[291] = 0;
   out_1264470315446835167[292] = 0;
   out_1264470315446835167[293] = 0;
   out_1264470315446835167[294] = 0;
   out_1264470315446835167[295] = 0;
   out_1264470315446835167[296] = 0;
   out_1264470315446835167[297] = 0;
   out_1264470315446835167[298] = 0;
   out_1264470315446835167[299] = 0;
   out_1264470315446835167[300] = 0;
   out_1264470315446835167[301] = 0;
   out_1264470315446835167[302] = 0;
   out_1264470315446835167[303] = 0;
   out_1264470315446835167[304] = 1;
   out_1264470315446835167[305] = 0;
   out_1264470315446835167[306] = 0;
   out_1264470315446835167[307] = 0;
   out_1264470315446835167[308] = 0;
   out_1264470315446835167[309] = 0;
   out_1264470315446835167[310] = 0;
   out_1264470315446835167[311] = 0;
   out_1264470315446835167[312] = 0;
   out_1264470315446835167[313] = 0;
   out_1264470315446835167[314] = 0;
   out_1264470315446835167[315] = 0;
   out_1264470315446835167[316] = 0;
   out_1264470315446835167[317] = 0;
   out_1264470315446835167[318] = 0;
   out_1264470315446835167[319] = 0;
   out_1264470315446835167[320] = 0;
   out_1264470315446835167[321] = 0;
   out_1264470315446835167[322] = 0;
   out_1264470315446835167[323] = 1;
}
void h_4(double *state, double *unused, double *out_504837883019573085) {
   out_504837883019573085[0] = state[6] + state[9];
   out_504837883019573085[1] = state[7] + state[10];
   out_504837883019573085[2] = state[8] + state[11];
}
void H_4(double *state, double *unused, double *out_7298575106004904198) {
   out_7298575106004904198[0] = 0;
   out_7298575106004904198[1] = 0;
   out_7298575106004904198[2] = 0;
   out_7298575106004904198[3] = 0;
   out_7298575106004904198[4] = 0;
   out_7298575106004904198[5] = 0;
   out_7298575106004904198[6] = 1;
   out_7298575106004904198[7] = 0;
   out_7298575106004904198[8] = 0;
   out_7298575106004904198[9] = 1;
   out_7298575106004904198[10] = 0;
   out_7298575106004904198[11] = 0;
   out_7298575106004904198[12] = 0;
   out_7298575106004904198[13] = 0;
   out_7298575106004904198[14] = 0;
   out_7298575106004904198[15] = 0;
   out_7298575106004904198[16] = 0;
   out_7298575106004904198[17] = 0;
   out_7298575106004904198[18] = 0;
   out_7298575106004904198[19] = 0;
   out_7298575106004904198[20] = 0;
   out_7298575106004904198[21] = 0;
   out_7298575106004904198[22] = 0;
   out_7298575106004904198[23] = 0;
   out_7298575106004904198[24] = 0;
   out_7298575106004904198[25] = 1;
   out_7298575106004904198[26] = 0;
   out_7298575106004904198[27] = 0;
   out_7298575106004904198[28] = 1;
   out_7298575106004904198[29] = 0;
   out_7298575106004904198[30] = 0;
   out_7298575106004904198[31] = 0;
   out_7298575106004904198[32] = 0;
   out_7298575106004904198[33] = 0;
   out_7298575106004904198[34] = 0;
   out_7298575106004904198[35] = 0;
   out_7298575106004904198[36] = 0;
   out_7298575106004904198[37] = 0;
   out_7298575106004904198[38] = 0;
   out_7298575106004904198[39] = 0;
   out_7298575106004904198[40] = 0;
   out_7298575106004904198[41] = 0;
   out_7298575106004904198[42] = 0;
   out_7298575106004904198[43] = 0;
   out_7298575106004904198[44] = 1;
   out_7298575106004904198[45] = 0;
   out_7298575106004904198[46] = 0;
   out_7298575106004904198[47] = 1;
   out_7298575106004904198[48] = 0;
   out_7298575106004904198[49] = 0;
   out_7298575106004904198[50] = 0;
   out_7298575106004904198[51] = 0;
   out_7298575106004904198[52] = 0;
   out_7298575106004904198[53] = 0;
}
void h_10(double *state, double *unused, double *out_6882348679984705681) {
   out_6882348679984705681[0] = 9.8100000000000005*sin(state[1]) - state[4]*state[8] + state[5]*state[7] + state[12] + state[15];
   out_6882348679984705681[1] = -9.8100000000000005*sin(state[0])*cos(state[1]) + state[3]*state[8] - state[5]*state[6] + state[13] + state[16];
   out_6882348679984705681[2] = -9.8100000000000005*cos(state[0])*cos(state[1]) - state[3]*state[7] + state[4]*state[6] + state[14] + state[17];
}
void H_10(double *state, double *unused, double *out_8618388991921738679) {
   out_8618388991921738679[0] = 0;
   out_8618388991921738679[1] = 9.8100000000000005*cos(state[1]);
   out_8618388991921738679[2] = 0;
   out_8618388991921738679[3] = 0;
   out_8618388991921738679[4] = -state[8];
   out_8618388991921738679[5] = state[7];
   out_8618388991921738679[6] = 0;
   out_8618388991921738679[7] = state[5];
   out_8618388991921738679[8] = -state[4];
   out_8618388991921738679[9] = 0;
   out_8618388991921738679[10] = 0;
   out_8618388991921738679[11] = 0;
   out_8618388991921738679[12] = 1;
   out_8618388991921738679[13] = 0;
   out_8618388991921738679[14] = 0;
   out_8618388991921738679[15] = 1;
   out_8618388991921738679[16] = 0;
   out_8618388991921738679[17] = 0;
   out_8618388991921738679[18] = -9.8100000000000005*cos(state[0])*cos(state[1]);
   out_8618388991921738679[19] = 9.8100000000000005*sin(state[0])*sin(state[1]);
   out_8618388991921738679[20] = 0;
   out_8618388991921738679[21] = state[8];
   out_8618388991921738679[22] = 0;
   out_8618388991921738679[23] = -state[6];
   out_8618388991921738679[24] = -state[5];
   out_8618388991921738679[25] = 0;
   out_8618388991921738679[26] = state[3];
   out_8618388991921738679[27] = 0;
   out_8618388991921738679[28] = 0;
   out_8618388991921738679[29] = 0;
   out_8618388991921738679[30] = 0;
   out_8618388991921738679[31] = 1;
   out_8618388991921738679[32] = 0;
   out_8618388991921738679[33] = 0;
   out_8618388991921738679[34] = 1;
   out_8618388991921738679[35] = 0;
   out_8618388991921738679[36] = 9.8100000000000005*sin(state[0])*cos(state[1]);
   out_8618388991921738679[37] = 9.8100000000000005*sin(state[1])*cos(state[0]);
   out_8618388991921738679[38] = 0;
   out_8618388991921738679[39] = -state[7];
   out_8618388991921738679[40] = state[6];
   out_8618388991921738679[41] = 0;
   out_8618388991921738679[42] = state[4];
   out_8618388991921738679[43] = -state[3];
   out_8618388991921738679[44] = 0;
   out_8618388991921738679[45] = 0;
   out_8618388991921738679[46] = 0;
   out_8618388991921738679[47] = 0;
   out_8618388991921738679[48] = 0;
   out_8618388991921738679[49] = 0;
   out_8618388991921738679[50] = 1;
   out_8618388991921738679[51] = 0;
   out_8618388991921738679[52] = 0;
   out_8618388991921738679[53] = 1;
}
void h_13(double *state, double *unused, double *out_1372880186268736183) {
   out_1372880186268736183[0] = state[3];
   out_1372880186268736183[1] = state[4];
   out_1372880186268736183[2] = state[5];
}
void H_13(double *state, double *unused, double *out_6733973186323060094) {
   out_6733973186323060094[0] = 0;
   out_6733973186323060094[1] = 0;
   out_6733973186323060094[2] = 0;
   out_6733973186323060094[3] = 1;
   out_6733973186323060094[4] = 0;
   out_6733973186323060094[5] = 0;
   out_6733973186323060094[6] = 0;
   out_6733973186323060094[7] = 0;
   out_6733973186323060094[8] = 0;
   out_6733973186323060094[9] = 0;
   out_6733973186323060094[10] = 0;
   out_6733973186323060094[11] = 0;
   out_6733973186323060094[12] = 0;
   out_6733973186323060094[13] = 0;
   out_6733973186323060094[14] = 0;
   out_6733973186323060094[15] = 0;
   out_6733973186323060094[16] = 0;
   out_6733973186323060094[17] = 0;
   out_6733973186323060094[18] = 0;
   out_6733973186323060094[19] = 0;
   out_6733973186323060094[20] = 0;
   out_6733973186323060094[21] = 0;
   out_6733973186323060094[22] = 1;
   out_6733973186323060094[23] = 0;
   out_6733973186323060094[24] = 0;
   out_6733973186323060094[25] = 0;
   out_6733973186323060094[26] = 0;
   out_6733973186323060094[27] = 0;
   out_6733973186323060094[28] = 0;
   out_6733973186323060094[29] = 0;
   out_6733973186323060094[30] = 0;
   out_6733973186323060094[31] = 0;
   out_6733973186323060094[32] = 0;
   out_6733973186323060094[33] = 0;
   out_6733973186323060094[34] = 0;
   out_6733973186323060094[35] = 0;
   out_6733973186323060094[36] = 0;
   out_6733973186323060094[37] = 0;
   out_6733973186323060094[38] = 0;
   out_6733973186323060094[39] = 0;
   out_6733973186323060094[40] = 0;
   out_6733973186323060094[41] = 1;
   out_6733973186323060094[42] = 0;
   out_6733973186323060094[43] = 0;
   out_6733973186323060094[44] = 0;
   out_6733973186323060094[45] = 0;
   out_6733973186323060094[46] = 0;
   out_6733973186323060094[47] = 0;
   out_6733973186323060094[48] = 0;
   out_6733973186323060094[49] = 0;
   out_6733973186323060094[50] = 0;
   out_6733973186323060094[51] = 0;
   out_6733973186323060094[52] = 0;
   out_6733973186323060094[53] = 0;
}
void h_14(double *state, double *unused, double *out_7023325220978415680) {
   out_7023325220978415680[0] = state[6];
   out_7023325220978415680[1] = state[7];
   out_7023325220978415680[2] = state[8];
}
void H_14(double *state, double *unused, double *out_8065380535409275122) {
   out_8065380535409275122[0] = 0;
   out_8065380535409275122[1] = 0;
   out_8065380535409275122[2] = 0;
   out_8065380535409275122[3] = 0;
   out_8065380535409275122[4] = 0;
   out_8065380535409275122[5] = 0;
   out_8065380535409275122[6] = 1;
   out_8065380535409275122[7] = 0;
   out_8065380535409275122[8] = 0;
   out_8065380535409275122[9] = 0;
   out_8065380535409275122[10] = 0;
   out_8065380535409275122[11] = 0;
   out_8065380535409275122[12] = 0;
   out_8065380535409275122[13] = 0;
   out_8065380535409275122[14] = 0;
   out_8065380535409275122[15] = 0;
   out_8065380535409275122[16] = 0;
   out_8065380535409275122[17] = 0;
   out_8065380535409275122[18] = 0;
   out_8065380535409275122[19] = 0;
   out_8065380535409275122[20] = 0;
   out_8065380535409275122[21] = 0;
   out_8065380535409275122[22] = 0;
   out_8065380535409275122[23] = 0;
   out_8065380535409275122[24] = 0;
   out_8065380535409275122[25] = 1;
   out_8065380535409275122[26] = 0;
   out_8065380535409275122[27] = 0;
   out_8065380535409275122[28] = 0;
   out_8065380535409275122[29] = 0;
   out_8065380535409275122[30] = 0;
   out_8065380535409275122[31] = 0;
   out_8065380535409275122[32] = 0;
   out_8065380535409275122[33] = 0;
   out_8065380535409275122[34] = 0;
   out_8065380535409275122[35] = 0;
   out_8065380535409275122[36] = 0;
   out_8065380535409275122[37] = 0;
   out_8065380535409275122[38] = 0;
   out_8065380535409275122[39] = 0;
   out_8065380535409275122[40] = 0;
   out_8065380535409275122[41] = 0;
   out_8065380535409275122[42] = 0;
   out_8065380535409275122[43] = 0;
   out_8065380535409275122[44] = 1;
   out_8065380535409275122[45] = 0;
   out_8065380535409275122[46] = 0;
   out_8065380535409275122[47] = 0;
   out_8065380535409275122[48] = 0;
   out_8065380535409275122[49] = 0;
   out_8065380535409275122[50] = 0;
   out_8065380535409275122[51] = 0;
   out_8065380535409275122[52] = 0;
   out_8065380535409275122[53] = 0;
}
#include <eigen3/Eigen/Dense>
#include <iostream>

typedef Eigen::Matrix<double, DIM, DIM, Eigen::RowMajor> DDM;
typedef Eigen::Matrix<double, EDIM, EDIM, Eigen::RowMajor> EEM;
typedef Eigen::Matrix<double, DIM, EDIM, Eigen::RowMajor> DEM;

void predict(double *in_x, double *in_P, double *in_Q, double dt) {
  typedef Eigen::Matrix<double, MEDIM, MEDIM, Eigen::RowMajor> RRM;

  double nx[DIM] = {0};
  double in_F[EDIM*EDIM] = {0};

  // functions from sympy
  f_fun(in_x, dt, nx);
  F_fun(in_x, dt, in_F);


  EEM F(in_F);
  EEM P(in_P);
  EEM Q(in_Q);

  RRM F_main = F.topLeftCorner(MEDIM, MEDIM);
  P.topLeftCorner(MEDIM, MEDIM) = (F_main * P.topLeftCorner(MEDIM, MEDIM)) * F_main.transpose();
  P.topRightCorner(MEDIM, EDIM - MEDIM) = F_main * P.topRightCorner(MEDIM, EDIM - MEDIM);
  P.bottomLeftCorner(EDIM - MEDIM, MEDIM) = P.bottomLeftCorner(EDIM - MEDIM, MEDIM) * F_main.transpose();

  P = P + dt*Q;

  // copy out state
  memcpy(in_x, nx, DIM * sizeof(double));
  memcpy(in_P, P.data(), EDIM * EDIM * sizeof(double));
}

// note: extra_args dim only correct when null space projecting
// otherwise 1
template <int ZDIM, int EADIM, bool MAHA_TEST>
void update(double *in_x, double *in_P, Hfun h_fun, Hfun H_fun, Hfun Hea_fun, double *in_z, double *in_R, double *in_ea, double MAHA_THRESHOLD) {
  typedef Eigen::Matrix<double, ZDIM, ZDIM, Eigen::RowMajor> ZZM;
  typedef Eigen::Matrix<double, ZDIM, DIM, Eigen::RowMajor> ZDM;
  typedef Eigen::Matrix<double, Eigen::Dynamic, EDIM, Eigen::RowMajor> XEM;
  //typedef Eigen::Matrix<double, EDIM, ZDIM, Eigen::RowMajor> EZM;
  typedef Eigen::Matrix<double, Eigen::Dynamic, 1> X1M;
  typedef Eigen::Matrix<double, Eigen::Dynamic, Eigen::Dynamic, Eigen::RowMajor> XXM;

  double in_hx[ZDIM] = {0};
  double in_H[ZDIM * DIM] = {0};
  double in_H_mod[EDIM * DIM] = {0};
  double delta_x[EDIM] = {0};
  double x_new[DIM] = {0};


  // state x, P
  Eigen::Matrix<double, ZDIM, 1> z(in_z);
  EEM P(in_P);
  ZZM pre_R(in_R);

  // functions from sympy
  h_fun(in_x, in_ea, in_hx);
  H_fun(in_x, in_ea, in_H);
  ZDM pre_H(in_H);

  // get y (y = z - hx)
  Eigen::Matrix<double, ZDIM, 1> pre_y(in_hx); pre_y = z - pre_y;
  X1M y; XXM H; XXM R;
  if (Hea_fun){
    typedef Eigen::Matrix<double, ZDIM, EADIM, Eigen::RowMajor> ZAM;
    double in_Hea[ZDIM * EADIM] = {0};
    Hea_fun(in_x, in_ea, in_Hea);
    ZAM Hea(in_Hea);
    XXM A = Hea.transpose().fullPivLu().kernel();


    y = A.transpose() * pre_y;
    H = A.transpose() * pre_H;
    R = A.transpose() * pre_R * A;
  } else {
    y = pre_y;
    H = pre_H;
    R = pre_R;
  }
  // get modified H
  H_mod_fun(in_x, in_H_mod);
  DEM H_mod(in_H_mod);
  XEM H_err = H * H_mod;

  // Do mahalobis distance test
  if (MAHA_TEST){
    XXM a = (H_err * P * H_err.transpose() + R).inverse();
    double maha_dist = y.transpose() * a * y;
    if (maha_dist > MAHA_THRESHOLD){
      R = 1.0e16 * R;
    }
  }

  // Outlier resilient weighting
  double weight = 1;//(1.5)/(1 + y.squaredNorm()/R.sum());

  // kalman gains and I_KH
  XXM S = ((H_err * P) * H_err.transpose()) + R/weight;
  XEM KT = S.fullPivLu().solve(H_err * P.transpose());
  //EZM K = KT.transpose(); TODO: WHY DOES THIS NOT COMPILE?
  //EZM K = S.fullPivLu().solve(H_err * P.transpose()).transpose();
  //std::cout << "Here is the matrix rot:\n" << K << std::endl;
  EEM I_KH = Eigen::Matrix<double, EDIM, EDIM>::Identity() - (KT.transpose() * H_err);

  // update state by injecting dx
  Eigen::Matrix<double, EDIM, 1> dx(delta_x);
  dx  = (KT.transpose() * y);
  memcpy(delta_x, dx.data(), EDIM * sizeof(double));
  err_fun(in_x, delta_x, x_new);
  Eigen::Matrix<double, DIM, 1> x(x_new);

  // update cov
  P = ((I_KH * P) * I_KH.transpose()) + ((KT.transpose() * R) * KT);

  // copy out state
  memcpy(in_x, x.data(), DIM * sizeof(double));
  memcpy(in_P, P.data(), EDIM * EDIM * sizeof(double));
  memcpy(in_z, y.data(), y.rows() * sizeof(double));
}




}
extern "C" {

void pose_update_4(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea) {
  update<3, 3, 0>(in_x, in_P, h_4, H_4, NULL, in_z, in_R, in_ea, MAHA_THRESH_4);
}
void pose_update_10(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea) {
  update<3, 3, 0>(in_x, in_P, h_10, H_10, NULL, in_z, in_R, in_ea, MAHA_THRESH_10);
}
void pose_update_13(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea) {
  update<3, 3, 0>(in_x, in_P, h_13, H_13, NULL, in_z, in_R, in_ea, MAHA_THRESH_13);
}
void pose_update_14(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea) {
  update<3, 3, 0>(in_x, in_P, h_14, H_14, NULL, in_z, in_R, in_ea, MAHA_THRESH_14);
}
void pose_err_fun(double *nom_x, double *delta_x, double *out_5103320166956144949) {
  err_fun(nom_x, delta_x, out_5103320166956144949);
}
void pose_inv_err_fun(double *nom_x, double *true_x, double *out_614922871520517293) {
  inv_err_fun(nom_x, true_x, out_614922871520517293);
}
void pose_H_mod_fun(double *state, double *out_8052736108059616805) {
  H_mod_fun(state, out_8052736108059616805);
}
void pose_f_fun(double *state, double dt, double *out_1772961777482451125) {
  f_fun(state,  dt, out_1772961777482451125);
}
void pose_F_fun(double *state, double dt, double *out_1264470315446835167) {
  F_fun(state,  dt, out_1264470315446835167);
}
void pose_h_4(double *state, double *unused, double *out_504837883019573085) {
  h_4(state, unused, out_504837883019573085);
}
void pose_H_4(double *state, double *unused, double *out_7298575106004904198) {
  H_4(state, unused, out_7298575106004904198);
}
void pose_h_10(double *state, double *unused, double *out_6882348679984705681) {
  h_10(state, unused, out_6882348679984705681);
}
void pose_H_10(double *state, double *unused, double *out_8618388991921738679) {
  H_10(state, unused, out_8618388991921738679);
}
void pose_h_13(double *state, double *unused, double *out_1372880186268736183) {
  h_13(state, unused, out_1372880186268736183);
}
void pose_H_13(double *state, double *unused, double *out_6733973186323060094) {
  H_13(state, unused, out_6733973186323060094);
}
void pose_h_14(double *state, double *unused, double *out_7023325220978415680) {
  h_14(state, unused, out_7023325220978415680);
}
void pose_H_14(double *state, double *unused, double *out_8065380535409275122) {
  H_14(state, unused, out_8065380535409275122);
}
void pose_predict(double *in_x, double *in_P, double *in_Q, double dt) {
  predict(in_x, in_P, in_Q, dt);
}
}

const EKF pose = {
  .name = "pose",
  .kinds = { 4, 10, 13, 14 },
  .feature_kinds = {  },
  .f_fun = pose_f_fun,
  .F_fun = pose_F_fun,
  .err_fun = pose_err_fun,
  .inv_err_fun = pose_inv_err_fun,
  .H_mod_fun = pose_H_mod_fun,
  .predict = pose_predict,
  .hs = {
    { 4, pose_h_4 },
    { 10, pose_h_10 },
    { 13, pose_h_13 },
    { 14, pose_h_14 },
  },
  .Hs = {
    { 4, pose_H_4 },
    { 10, pose_H_10 },
    { 13, pose_H_13 },
    { 14, pose_H_14 },
  },
  .updates = {
    { 4, pose_update_4 },
    { 10, pose_update_10 },
    { 13, pose_update_13 },
    { 14, pose_update_14 },
  },
  .Hes = {
  },
  .sets = {
  },
  .extra_routines = {
  },
};

ekf_lib_init(pose)
