 #' Run the full normalization pipeline
#⌄ enclosing_range_start scip-r cran testpkg 0.1.0 run_pipeline().
 run_pipeline <- function(x, clip = TRUE) {
#^^^^^^^^^^^^ definition scip-r cran testpkg 0.1.0 run_pipeline().
#             kind Function
#             signature_documentation
#             > run_pipeline(x, clip = TRUE)
#             documentation
#             > run_pipeline <- function(x, clip = TRUE) {
#             documentation
#             > @export
#                         ^ definition local 0
#                            ^^^^ definition local 1
   y <- zscore(x)
#  ^ definition local 2
#       ^^^^^^ reference scip-r cran testpkg 0.1.0 zscore().
#              ^ reference local 0
   if (clip) {
#      ^^^^ reference local 1
     y <- winsorize(y)
#    ^ reference local 2
#         ^^^^^^^^^ reference scip-r cran testpkg 0.1.0 winsorize().
#                   ^ reference local 2
   }
   y
#  ^ reference local 2
 }
#⌃ enclosing_range_end scip-r cran testpkg 0.1.0 run_pipeline().
 
